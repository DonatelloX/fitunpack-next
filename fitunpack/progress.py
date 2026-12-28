"""Stage progress: completion percentage, throughput and the current stage.

A stage reports bytes itself, or its child processes are sampled through
``/proc/<pid>/io``. The sampling needs no cooperation from a decoder, and a
percentage derived from it stays below 100% until the stage really finishes.
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import threading
from time import monotonic

from .terminal import columns, progress_line

TTY_INTERVAL = 0.5
LOG_INTERVAL = 30.0
WINDOW_SECONDS = 10.0


def _descendants():
    """Find live descendants by parent PID; not every kernel lists children."""
    parents = {}
    for entry in os.scandir("/proc"):
        if entry.name.isdigit():
            try:
                # The command name may contain spaces and parentheses.
                fields = Path(entry.path, "stat").read_text().rpartition(")")[2].split()
                parents.setdefault(int(fields[1]), []).append(int(entry.name))
            except (OSError, ValueError, IndexError):
                pass
    pending, found = [os.getpid()], []
    while pending:
        children = parents.get(pending.pop(), [])
        found += children
        pending += children
    return found


def child_io():
    """Bytes read and written so far by the live descendants of this process."""
    read = written = 0
    for child in _descendants():
        try:
            fields = dict(
                line.split(": ") for line in Path(f"/proc/{child}/io").read_text().splitlines()
            )
            read += int(fields["rchar"])
            written += int(fields["wchar"])
        except (OSError, ValueError, KeyError):
            pass
    return read, written


class Stage:
    def __init__(self, name, *, input_size=0, output_size=0, children=False):
        self.name = name
        self.input_size, self.output_size = input_size, output_size
        self.children = children
        self.read = self.written = 0
        self.samples = deque([(monotonic(), 0)])

    def update(self, *, read=None, written=None):
        """Record absolute byte counts. Workers may call this from any thread."""
        if read is not None:
            self.read = max(self.read, read)
        if written is not None:
            self.written = max(self.written, written)

    def advance(self, count):
        self.written += count

    def sample(self):
        if self.children:
            read, written = child_io()
            self.update(read=read, written=written)
        now = monotonic()
        self.samples.append((now, self.written or self.read))
        while len(self.samples) > 2 and now - self.samples[0][0] > WINDOW_SECONDS:
            self.samples.popleft()

    @property
    def fraction(self):
        """Completion in 0..0.99, or None when neither size is known."""
        known = [
            done / size
            for done, size in ((self.written, self.output_size), (self.read, self.input_size))
            if size
        ]
        return min(known[0], 0.99) if known else None

    @property
    def throughput(self):
        (start, before), (end, after) = self.samples[0], self.samples[-1]
        return (after - before) / (end - start) if end > start else 0.0


class Progress:
    """Render one live line on a terminal, or a periodic log line elsewhere."""

    def __init__(self, log=print, *, enabled=True, stream=None, interval=None):
        self._log, self.enabled = log, enabled
        self.stream = stream if stream is not None else sys.stderr
        self.live = enabled and self.stream.isatty()
        self.interval = interval or (TTY_INTERVAL if self.live else LOG_INTERVAL)
        self._lock = threading.RLock()
        self._drawn = False
        self._tick = 0
        self.archive = ""
        self.total = self.finished = 0
        self._archive_size = 0
        self._steps = self._step = 0

    def log(self, message):
        with self._lock:
            self._clear()
            self._log(message)

    def plan(self, total):
        self.total, self.finished = total, 0

    def start_archive(self, label, size, steps):
        self.archive, self._archive_size = label, size
        self._steps, self._step = max(steps, 1), 0

    def finish_archive(self):
        self.finished += self._archive_size
        self.archive, self._archive_size = "", 0
        self._steps = self._step = 0

    def skip_steps(self, count):
        self._step += count

    def render(self, stage):
        percent = "  --" if stage.fraction is None else f"{stage.fraction * 100:.1f}%"
        parts = [f"{stage.name} {percent}", f"{stage.throughput / (1 << 20):.1f} MiB/s"]
        if self._steps:
            parts[0] = f"stage {self._step + 1}/{self._steps} " + parts[0]
        if self.archive:
            parts.insert(0, self.archive)
        overall = self.overall(stage)
        if overall is not None:
            parts.append(f"overall {overall * 100:.1f}%")
        return " | ".join(parts)

    def overall(self, stage):
        """Completion of the whole run in 0..1, or None without a plan."""
        if not self.total:
            return None
        share = min((self._step + (stage.fraction or 0)) / self._steps, 1) if self._steps else 0
        return min((self.finished + self._archive_size * share) / self.total, 1)

    def _live_line(self, stage):
        width = columns(self.stream)
        if not getattr(self.stream, "decorated", False):
            return self.render(stage)[:width - 1]
        self._tick += 1
        return progress_line(
            width, self._tick, archive=self.archive, step=self._step + 1, steps=self._steps,
            name=stage.name, fraction=stage.fraction, rate=stage.throughput / (1 << 20),
            overall=self.overall(stage),
        )

    def _clear(self):
        if self._drawn:
            self.stream.write("\r\x1b[K")
            self.stream.flush()
            self._drawn = False

    def _show(self, stage):
        stage.sample()
        with self._lock:
            if self.live:
                self.stream.write("\r\x1b[K" + self._live_line(stage))
                self.stream.flush()
                self._drawn = True
            else:
                self._log("  progress: " + self.render(stage))

    @contextmanager
    def stage(self, name, *, input_size=0, output_size=0, children=False):
        current = Stage(name, input_size=input_size, output_size=output_size, children=children)
        stop = threading.Event()

        def monitor():
            while not stop.wait(self.interval):
                self._show(current)

        thread = threading.Thread(target=monitor, daemon=True) if self.enabled else None
        if thread:
            thread.start()
        try:
            yield current
        finally:
            stop.set()
            if thread:
                thread.join()
            with self._lock:
                self._clear()
        if self._steps:
            self._step += 1
