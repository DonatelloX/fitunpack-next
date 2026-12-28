"""Colors and icons for an interactive terminal.

Messages are plain text everywhere else in the package. ``decorated`` restyles
them while they are written to a terminal, so pipes, log files and tests keep the
exact text. ``NO_COLOR``, ``TERM=dumb`` or a non-UTF-8 terminal turn it off.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import re
import sys
import threading

RESET = "\x1b[0m"
BOLD, DIM, RED, GREEN, YELLOW, CYAN = (f"\x1b[{code}m" for code in (1, 2, 31, 32, 33, 36))
OK, WARN, FAIL = f"{GREEN}✔{RESET}", f"{YELLOW}⚠{RESET}", f"{RED}✖{RESET}"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def supported(stream):
    """Whether a stream is a terminal that shows colors and icons."""
    encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
    return (
        stream.isatty() and encoding == "utf8"
        and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
    )


def columns(stream):
    try:
        return os.get_terminal_size(stream.fileno()).columns or 80
    except (OSError, ValueError):
        return 80


def paint(style, text):
    return f"{style}{text}{RESET}"


def human(size):
    size = float(size)
    for unit in ("B", "KiB", "MiB"):
        if size < 1024:
            return f"{size:.0f} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} GiB"


def _state(match, _width):
    name, text = match.groups()
    # UNVERIFIED and INCOMPLETE contain the names of the good states.
    if re.search("FAILED|CORRUPTED", name):
        icon, color = FAIL, RED
    elif re.search("(?<!UN)VERIFIED|COMPLETED", name):
        icon, color = OK, GREEN
    else:
        icon, color = WARN, YELLOW
    return f"{icon} {paint(BOLD + color, name)}{text}"


def _field(match, _width):
    return f"   {paint(DIM, f'{match[1]:<16}')} {match[2]}"


def _command(match, width):
    program, _, arguments = match[1].partition(" ")
    text = f"{os.path.basename(program)} {arguments}"
    room = max(width - 6, 10)
    return "   " + paint(DIM, "$ " + (text if len(text) <= room else text[:room - 1] + "…"))


def _decoded(match, _width):
    _, method, read, written, seconds, rate = match.groups()
    return (
        f"   {OK} {method}  {human(read)} → {human(written)}"
        f"  {paint(DIM, f'{seconds} s, {rate} MiB/s')}"
    )


# The first matching rule restyles the line. Other lines stay as they are.
_RULES = [(re.compile(pattern), style) for pattern, style in (
    (r"repack folder: (.*)", lambda m, w: f"📦 {paint(BOLD, 'Repack')}  {m[1]}"),
    (r"  (setup\.exe|data archives|checksum files|output|resume data): +(.*)", _field),
    (r"\s*warning: (.*)", lambda m, w: f"   {WARN} {paint(YELLOW, m[1])}"),
    (r"(?:fitunpack: )?error: (.*)", lambda m, w: f"{FAIL} {paint(BOLD + RED, 'error')}  {m[1]}"),
    (r"  FAIL (.*)", lambda m, w: f"   {FAIL} {m[1]}"),
    (r"  (\d+)/(\d+) OK", lambda m, w: f"   {OK if m[1] == m[2] else FAIL} {m[1]}/{m[2]} OK"),
    (r"verifying archives\.\.\.", lambda m, w: f"\n🔍 {paint(BOLD, 'Verifying archives')}"),
    (r"extracting to (.*) using (.*)",
     lambda m, w: f"\n📂 {paint(BOLD, 'Extracting')}  {m[1]}  {paint(DIM, m[2])}"),
    (r"disk space(.*?): (.*)", lambda m, w: f"💾 {paint(BOLD, 'Disk space')}{m[1]}  {m[2]}"),
    (r"(\S[^:]*): selected (\S+)",
     lambda m, w: f"\n{paint(CYAN, '▶')} {paint(BOLD, m[1])}  {paint(CYAN, m[2])}"),
    (r"(\S[^:]*): native (\S+)", lambda m, w: f"   {paint(CYAN, '•')} {m[2]}"),
    (r"(\S[^:]*): (\S+) (\d+) -> (\d+) bytes, ([\d.]+) s, ([\d.]+) MiB/s", _decoded),
    (r"(\S[^:]*): all decoded file CRCs verified",
     lambda m, w: f"   {OK} {paint(GREEN, 'all decoded file CRCs verified')}"),
    (r"  \$ (.*)", _command),
    (r"  (\| .*|fitunpack-recon .*)", lambda m, w: "   " + paint(DIM, m[1])),
    (r"steam: (.*)", lambda m, w: f"🎮 {paint(BOLD, 'Steam')}  {m[1]}"),
    (r"(INTERRUPTED|[A-Z0-9]+(?:_[A-Z0-9]+)*_(?:(?:UN)?VERIFIED(?:_PREVIOUSLY)?|COMPLETED"
     r"|INCOMPLETE|CORRUPTED|FAILED|BLOCKED|REQUIRED|UNSUPPORTED))((?: .*)?)", _state),
)]


def decorate(line, width=80):
    """Restyle one message without its line end."""
    for pattern, style in _RULES:
        match = pattern.fullmatch(line)
        if match:
            return style(match, width)
    return line


def progress_line(width, tick, *, archive, step, steps, name, fraction, rate, overall):
    """One live line. The stage name comes last, because a narrow terminal cuts the end."""
    size = 24 if width >= 90 else 10
    filled = round((fraction or 0) * size)
    parts = [(CYAN, f"   {SPINNER[tick % len(SPINNER)]} ")]
    if archive:
        parts.append((BOLD, archive + "  "))
    parts += [
        (GREEN, "━" * filled), (DIM, "─" * (size - filled)),
        (BOLD, "    --" if fraction is None else f" {fraction * 100:5.1f}%"),
        ("", f"  {rate:.1f} MiB/s"),
    ]
    if overall is not None:
        parts.append((CYAN, f"  total {overall * 100:.1f}%"))
    parts.append((DIM, "  " + (f"{step}/{steps} " if steps else "") + name))
    line, room = "", width - 1
    for style, text in parts:
        text = text[:room]
        room -= len(text)
        if text:
            line += paint(style, text) if style else text
    return line


class Terminal:
    """Restyle the complete lines written to a terminal stream."""

    decorated = True

    def __init__(self, stream):
        self._stream, self._pending = stream, ""
        self._lock = threading.RLock()

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def write(self, text):
        with self._lock:
            if text.startswith("\r"):  # A live line controls the cursor itself.
                self._drain()
                self._stream.write(text)
                return len(text)
            *lines, self._pending = (self._pending + text).split("\n")
            width = columns(self._stream) if lines else 0
            for line in lines:
                self._stream.write(decorate(line, width) + "\n")
            return len(text)

    def _drain(self):
        pending, self._pending = self._pending, ""
        if pending:
            self._stream.write(pending)

    def flush(self):
        with self._lock:
            self._drain()
            self._stream.flush()


@contextmanager
def decorated():
    """Restyle the standard streams that are terminals, then restore them."""
    saved = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = (
        Terminal(stream) if stream is not None and supported(stream) else stream
        for stream in saved
    )
    try:
        yield
    finally:
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, Terminal):
                stream.flush()
        sys.stdout, sys.stderr = saved
