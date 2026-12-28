"""Buffer, memory and disk budgets."""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys

from .errors import ResourceError, UsageError

KIB, MIB, GIB = 1 << 10, 1 << 20, 1 << 30
MINIMUM_BUFFER, DEFAULT_BUFFER, MAXIMUM_BUFFER = 256 * KIB, 8 * MIB, 64 * MIB
# Plan, hash and checkpoint records of one file: 1.3 KiB measured with 100,000 files.
RECORD_MEMORY = 2 * KIB
# Modules and small objects allocated after the budget was computed.
RESERVE = 2 * MIB
FAT32_LIMIT = (4 << 30) - 1
_UNITS = {"": 1, "K": KIB, "M": MIB, "G": GIB, "T": 1 << 40}


def parse_size(text: str) -> int:
    """Read a byte count such as ``8MiB``, ``512K`` or ``1048576`` (powers of 1024)."""
    match = re.fullmatch(r"(\d+)\s*(?:([KMGT])(?:i?B)?|B)?", text.strip(), re.IGNORECASE)
    if not match:
        raise UsageError(f"not a size: {text!r}")
    return int(match[1]) * _UNITS[(match[2] or "").upper()]


def format_size(count) -> str:
    for unit, size in (("GiB", GIB), ("MiB", MIB), ("KiB", KIB)):
        if count >= size:
            return f"{count / size:.2f} {unit}"
    return f"{count} B"


def _resident():
    """Current memory of this process."""
    try:
        # Not ru_maxrss, which a child process inherits from a larger parent.
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
    except ImportError:
        return 32 * MIB
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * KIB


def choose_buffer(requested=None, memory_limit=None, records=0) -> int:
    """Return the buffer size, reduced when the memory budget is smaller."""
    size = DEFAULT_BUFFER if requested is None else requested
    if not MINIMUM_BUFFER <= size <= MAXIMUM_BUFFER:
        raise UsageError(
            f"buffer size must be between {format_size(MINIMUM_BUFFER)} and {format_size(MAXIMUM_BUFFER)}"
        )
    if memory_limit is not None:
        available = memory_limit - _resident() - RESERVE - records * RECORD_MEMORY
        if available < MINIMUM_BUFFER:
            raise ResourceError(
                f"memory limit of {format_size(memory_limit)} is too low; at least "
                f"{format_size(memory_limit - available + MINIMUM_BUFFER)} is needed"
            )
        size = min(size, available // (64 * KIB) * (64 * KIB))
    return size


def existing_parent(path) -> Path:
    path = Path(path).resolve()
    while not path.exists():
        path = path.parent
    return path


def free_space(path) -> int:
    info = os.statvfs(existing_parent(path))
    return info.f_bavail * info.f_frsize


def safety_margin(size) -> int:
    """One percent, between 1 and 256 MiB, for checkpoints and other writers."""
    return min(max(size // 100, MIB), 256 * MIB)


def filesystem_type(path) -> str | None:
    """Type of the mount holding ``path``, or None where it is not known."""
    device = os.stat(existing_parent(path)).st_dev
    wanted = f"{os.major(device)}:{os.minor(device)}"
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        mount, _, details = line.partition(" - ")
        if mount.split()[2] == wanted:
            return details.split()[0]
    return None


def check_file_limit(path, largest):
    if largest > FAT32_LIMIT and filesystem_type(path) in ("vfat", "msdos"):
        raise ResourceError(
            f"a file of {format_size(largest)} does not fit on FAT32, whose limit is 4 GiB"
        )


def check_space(path, required):
    available = free_space(path)
    if available < required:
        raise ResourceError(
            f"not enough disk space: {format_size(required)} required, {format_size(available)} available"
        )
