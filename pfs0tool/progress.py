"""Progress events, separate from their rendering."""

from __future__ import annotations

from collections import deque
from time import monotonic

SCHEMA_VERSION = 1
DEFAULT_INTERVAL = 0.25
WINDOW_SECONDS = 5.0
# Less history than this gives no usable speed.
MINIMUM_WINDOW = 0.2
# Shown until the final publication has succeeded.
UNFINISHED_PERCENT = 99.99


class Meter:
    """Turn byte counts into throttled events with speed and ETA.

    ``total`` covers every planned pass over the payloads. Paused time is left
    out of all times. ``max_gap`` limits what a single step may add to them,
    for callers that suspend the whole process from outside.
    """

    def __init__(self, operation, callback=None, *, total=0, interval=DEFAULT_INTERVAL,
                 max_gap=None, clock=monotonic):
        self.operation, self.callback = operation, callback
        self.total, self.interval = total, interval
        self._max_gap, self._clock = max_gap, clock
        self._last_tick, self._active = clock(), 0.0
        self._paused = False
        self._before = 0  # Bytes of the phases already finished.
        self._highest = self._phase_highest = 0.0
        self.state = "PLANNING"
        self.phase, self.phase_total, self.phase_done = None, 0, 0
        self._phase_start = (0.0, 0)
        self._samples = deque([(0.0, 0)])
        self._last_event = None
        self.files_total = self.files_done = 0
        self.file, self.file_size, self.file_done = None, 0, 0
        self._finished = self._phase_finished = False

    def _time(self):
        now = self._clock()
        if not self._paused:
            gap = now - self._last_tick
            self._active += gap if self._max_gap is None else min(gap, self._max_gap)
        self._last_tick = now
        return self._active

    def _emit(self, event):
        if self.callback:
            self.callback({"schema_version": SCHEMA_VERSION, **event})

    def set_state(self, state, **details):
        self.state = state
        self._emit({"event": "state", "operation": self.operation, "state": state, **details})

    def message(self, text):
        self._emit({"event": "message", "operation": self.operation, "message": text})

    def begin(self, phase, total, *, start=0, files_total=0, files_done=0):
        """Start a phase; ``start`` bytes of it were completed by an earlier run."""
        self.phase, self.phase_total, self.phase_done = phase, total, start
        self.files_total, self.files_done = files_total, files_done
        self.file, self.file_size, self.file_done = None, 0, 0
        self._phase_finished, self._phase_highest = False, 0.0
        now = self._time()
        self._phase_start = (now, start)
        self._samples = deque([(now, start)])
        self._publish(now)

    def start_file(self, name, size, done=0):
        self.file, self.file_size, self.file_done = name, size, done

    def advance(self, count):
        self.phase_done += count
        self.file_done += count
        now = self._time()
        if self._last_event is None or now - self._last_event >= self.interval:
            self._publish(now)

    def finish_file(self):
        self.files_done += 1

    def end(self):
        """Finish the current phase and count its bytes as completed."""
        self._phase_finished = True
        self._publish(self._time())
        self._before += self.phase_done
        self.phase_total = self.phase_done = 0

    def pause(self):
        self._publish(self._time(), paused=True)
        self._paused = True

    def unpause(self):
        now = self._time()
        self._paused = False
        # Speed before the pause says nothing about the disk after it.
        self._samples = deque([(now, self.phase_done)])

    def complete(self):
        self._finished = True
        self._publish(self._time())

    @property
    def overall_done(self):
        return self._before + self.phase_done

    def _percentages(self):
        if self._finished:
            return 100.0, 100.0
        done, total = self.phase_done, self.phase_total
        phase = 100.0 if self._phase_finished else min(100.0 * done / total, 100.0) if total else 0.0
        self._phase_highest = phase = max(self._phase_highest, phase)
        overall = 100.0 * self.overall_done / self.total if self.total else 0.0
        self._highest = max(self._highest, min(overall, UNFINISHED_PERCENT))
        return phase, self._highest

    def _publish(self, now, *, paused=False):
        if not self.callback:
            return
        self._last_event = now
        self._samples.append((now, self.phase_done))
        while len(self._samples) > 2 and now - self._samples[1][0] >= WINDOW_SECONDS:
            self._samples.popleft()
        (since, before) = self._samples[0]
        span = now - since
        speed = (self.phase_done - before) / span if span >= MINIMUM_WINDOW else None
        began, start = self._phase_start
        average = (self.phase_done - start) / (now - began) if now > began else None
        known = speed and not paused and not self._finished
        phase_percent, overall_percent = self._percentages()
        file_percent = None
        if self.file is not None:
            file_percent = 100.0 * self.file_done / self.file_size if self.file_size else 100.0
        self._emit({
            "event": "progress",
            "operation": self.operation,
            "phase": self.phase,
            "state": self.state,
            "phase_percent": round(phase_percent, 2),
            "overall_percent": round(overall_percent, 2),
            "bytes_processed": self.phase_done,
            "bytes_total": self.phase_total,
            "overall_bytes_processed": self.overall_done,
            "overall_bytes_total": self.total,
            "files_completed": self.files_done,
            "files_total": self.files_total,
            "current_file": self.file,
            "current_file_percent": None if file_percent is None else round(file_percent, 2),
            "speed_bytes_per_second": None if speed is None else int(speed),
            "average_speed_bytes_per_second": None if average is None else int(average),
            "elapsed_seconds": round(now, 1),
            # The second estimate assumes the current speed for the later passes.
            "eta_seconds": round((self.phase_total - self.phase_done) / speed) if known else None,
            "overall_eta_seconds": round((self.total - self.overall_done) / speed) if known else None,
            "paused": paused,
        })
