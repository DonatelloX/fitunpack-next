"""Renderers that turn progress events into text or JSON Lines."""

from __future__ import annotations

import json
import os

from .progress import DEFAULT_INTERVAL
from .resources import format_size

MODES = ("auto", "bar", "compact", "plain", "json", "none")
PLAIN_INTERVAL = 5.0
BAR_WIDTH = 30


def _clock(seconds):
    if seconds is None:
        return "--:--:--"
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def _speed(value):
    return "--" if value is None else f"{value / (1 << 20):.1f} MiB/s"


def _amount(event):
    return f"{format_size(event['bytes_processed'])} / {format_size(event['bytes_total'])}"


def compact_line(event):
    label = "PAUSED" if event["paused"] else event["phase"].upper()
    return (
        f"PFS0 {label} {event['phase_percent']:.2f}% | {_amount(event)} | "
        f"{_speed(event['speed_bytes_per_second'])} | ETA {_clock(event['eta_seconds'])} | "
        f"{event['files_completed']}/{event['files_total']} | overall {event['overall_percent']:.2f}%"
    )


def bar_lines(event):
    filled = int(event["phase_percent"] * BAR_WIDTH / 100)
    bar = ("=" * filled + ">").ljust(BAR_WIDTH, "-")[:BAR_WIDTH]
    paused, current = event["paused"], event["current_file_percent"]

    def eta(key):
        return "unavailable" if paused else _clock(event[key])

    lines = [
        f"PFS0 {event['operation'].upper()}{' PAUSED' if paused else ''}",
        f"Phase:       {event['phase']}",
        f"[{bar}] {event['phase_percent']:.2f}%",
        _amount(event),
        f"Speed:       {_speed(event['speed_bytes_per_second'])}"
        f"   Average: {_speed(event['average_speed_bytes_per_second'])}",
        f"Elapsed:     {_clock(event['elapsed_seconds'])}   ETA: {eta('eta_seconds')}",
        f"Overall:     {event['overall_percent']:.2f}%   ETA: {eta('overall_eta_seconds')}",
        f"Files:       {event['files_completed']}/{event['files_total']}",
        f"Current:     {event['current_file'] or '-'}"
        + ("" if current is None else f" ({current:.2f}%)"),
    ]
    return lines + ["Press P to resume."] if paused else lines


class JsonRenderer:
    """One JSON object per line and nothing else."""

    def __init__(self, stream):
        self.stream = stream

    def __call__(self, event):
        self.stream.write(json.dumps(event) + "\n")
        self.stream.flush()

    def close(self):
        pass


class PlainRenderer:
    """Lines for logs: states, notes and periodic progress, without ANSI codes."""

    def __init__(self, stream):
        self.stream = stream

    def __call__(self, event):
        if event["event"] == "progress":
            self.stream.write(compact_line(event) + "\n")
        elif event["event"] == "state":
            self.stream.write(f"PFS0 {event['operation'].upper()} state: {event['state']}\n")
        else:
            self.stream.write(f"note: {event['message']}\n")
        self.stream.flush()

    def close(self):
        pass


class LiveRenderer:
    """Redraw one line or one block on a terminal."""

    def __init__(self, stream, *, compact):
        self.stream, self.compact = stream, compact
        self.drawn = 0

    def _clear(self):
        if self.drawn:
            up = f"\x1b[{self.drawn - 1}A" if self.drawn > 1 else ""
            self.stream.write(f"\r{up}\x1b[J")
            self.drawn = 0

    def __call__(self, event):
        if event["event"] == "state":
            return
        self._clear()
        if event["event"] == "message":
            self.stream.write(f"note: {event['message']}\n")
        else:
            try:
                columns = os.get_terminal_size(self.stream.fileno()).columns or 80
            except (OSError, ValueError):
                columns = 80
            lines = [compact_line(event)] if self.compact else bar_lines(event)
            # A wrapped line would break the cursor movement of the next redraw.
            self.stream.write("\n".join(line[:columns - 1] for line in lines))
            self.drawn = len(lines)
        self.stream.flush()

    def close(self):
        if self.drawn:
            self.stream.write("\n")
            self.stream.flush()
            self.drawn = 0


def make_renderer(mode, stream):
    """Return a renderer and its default interval, or None for no progress."""
    if mode == "none":
        return None, None
    if mode == "json":
        return JsonRenderer(stream), DEFAULT_INTERVAL
    if mode == "plain" or not stream.isatty():
        return PlainRenderer(stream), PLAIN_INTERVAL
    return LiveRenderer(stream, compact=mode == "compact"), DEFAULT_INTERVAL
