"""Byte-exact extraction of the stored payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
import errno
import hashlib
import os
from pathlib import Path
import stat

from .writer import CHECKPOINT_OVERHEAD, publish_file
from .errors import FormatError, ResourceError, StateError, VerificationError
from .lifecycle import Control, locked
from .progress import DEFAULT_INTERVAL, Meter
from .reader import Container
from .resources import check_file_limit, check_space, choose_buffer, safety_margin
from .verification import drop_cache

LOCK_NAME = ".pfs0-tool.lock"
PART_NAME = ".pfs0-tool.part"


@dataclass
class ExtractResult:
    output_dir: str
    files: list
    skipped: list = field(default_factory=list)


def extract(path, output_dir, *, overwrite=False, resume=False, dry_run=False, buffer_size=None,
            memory_limit=None, control=None, on_event=None,
            progress_interval=DEFAULT_INTERVAL) -> ExtractResult:
    """Write each payload to its own file and read it back before naming it.

    ``resume`` keeps files whose whole content already matches the container.
    """
    control = control or Control()
    output_dir = Path(output_dir).resolve()
    meter = Meter("extract", on_event, interval=progress_interval)
    with Container(path) as container:
        entries = container.entries
        if len({entry.name.casefold() for entry in entries}) != len(entries):
            raise FormatError("names that differ only by case cannot be extracted safely")
        if any(entry.name in (LOCK_NAME, PART_NAME) for entry in entries):
            raise FormatError("a name is reserved for temporary files")
        total = sum(entry.size for entry in entries)
        largest = max((entry.size for entry in entries), default=0)
        present = [entry for entry in entries if _regular(output_dir / entry.name, overwrite)]
        if present and not (overwrite or resume):
            raise StateError(f"destination exists: {output_dir / present[0].name}")
        kept = {
            entry.name for entry in present
            if resume and not (output_dir / entry.name).is_symlink()
            and (output_dir / entry.name).stat().st_size == entry.size
        }
        for entry in present:
            if entry.name not in kept and not overwrite:
                raise StateError(f"existing file differs from the container: {output_dir / entry.name}")
        check_file_limit(output_dir, largest)
        needed = sum(entry.size for entry in entries if entry.name not in kept)
        check_space(output_dir, needed + CHECKPOINT_OVERHEAD + safety_margin(needed))
        meter.set_state("PLAN_COMPLETED")
        result = ExtractResult(str(output_dir), [])
        if dry_run:
            result.files = [{"name": e.name, "size": e.size, "sha256": None} for e in entries]
            result.skipped = sorted(kept)
            return result
        buffer = bytearray(choose_buffer(buffer_size, memory_limit, len(entries)))
        output_dir.mkdir(parents=True, exist_ok=True)
        # Every payload is read once from the container and once from its copy.
        meter.total = 2 * total
        with locked(output_dir / LOCK_NAME):
            meter.set_state("WRITING")
            meter.begin("extracting", 2 * total, files_total=len(entries))
            part = output_dir / PART_NAME
            try:
                for entry in entries:
                    target = output_dir / entry.name
                    meter.start_file(entry.name, 2 * entry.size)
                    digest = None
                    if entry.name in kept:
                        digest = _hash_entry(container, entry, buffer, meter, control)
                        if _hash_file(target, entry.size, buffer, meter, control) == digest:
                            result.skipped.append(entry.name)
                        elif overwrite:
                            meter.total += 2 * entry.size
                            meter.phase_total += 2 * entry.size
                            digest = None
                        else:
                            raise StateError(f"existing file differs from the container: {target}")
                    if digest is None:
                        digest = _copy(container, entry, part, buffer, meter, control)
                        publish_file(part, target, overwrite=overwrite)
                    meter.finish_file()
                    result.files.append({"name": entry.name, "size": entry.size, "sha256": digest})
            finally:
                if os.path.lexists(part):
                    os.unlink(part)
            meter.end()
    meter.complete()
    meter.set_state("COMPLETED")
    meter.set_state("VERIFIED")
    return result


def _regular(path, overwrite):
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode) and not (overwrite and stat.S_ISLNK(mode)):
        raise StateError(f"destination exists and is not a regular file: {path}")
    return True


def _hash_entry(container, entry, buffer, meter, control, out=None):
    """Hash one stored payload and optionally write it to ``out``."""
    digest = hashlib.sha256()
    control.boundary(meter)
    for chunk in container.chunks(entry, buffer):
        digest.update(chunk)
        rest = chunk if out is not None else b""
        while rest:
            rest = rest[out.write(rest):]
        meter.advance(len(chunk))
        control.boundary(meter)
    return digest.hexdigest()


def _hash_file(path, size, buffer, meter, control):
    digest, view = hashlib.sha256(), memoryview(buffer)
    with open(path, "rb", buffering=0) as stream:
        while size:
            count = stream.readinto(view[:min(size, len(view))])
            if not count:
                return None
            digest.update(view[:count])
            size -= count
            meter.advance(count)
            control.boundary(meter)
    return digest.hexdigest()


def _copy(container, entry, part, buffer, meter, control):
    if os.path.lexists(part):  # Left by a killed run; the lock is ours now.
        os.unlink(part)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        with open(os.open(part, flags, 0o666), "wb", buffering=0) as out:
            digest = _hash_entry(container, entry, buffer, meter, control, out)
            os.fsync(out.fileno())
            drop_cache(out.fileno())
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
            raise ResourceError(f"{error.strerror} while extracting {entry.name!r}") from error
        raise
    if _hash_file(part, entry.size, buffer, meter, control) != digest:
        raise VerificationError(f"{entry.name!r} was not written correctly")
    return digest
