"""Checksum parsing and parallel verification of repack data files."""
from __future__ import annotations

import hashlib
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from . import receipts

CHUNK = 4 * 1024 * 1024


class Integrity:
    """Why the archives are, or are not, verified against their checksum list."""

    MANIFEST_MISSING = "CHECKSUM_MANIFEST_MISSING"
    NOT_STARTED = "CHECKSUM_VERIFICATION_NOT_STARTED"
    VERIFIED = "ARCHIVE_VERIFIED"
    FAILED = "ARCHIVE_VERIFICATION_FAILED"
    CACHED = "ARCHIVE_VERIFIED_PREVIOUSLY"


NO_LIST = "no *.md5 or *.sfv list was found next to the archives or in an MD5 folder"


def unverified(has_list, why, advice=""):
    """Describe archives that were not checked, and suggest only what can work."""
    if not has_list:
        return (
            f"ARCHIVE_UNVERIFIED {Integrity.MANIFEST_MISSING}: {NO_LIST}; "
            "checksum verification is not possible"
        )
    return f"ARCHIVE_UNVERIFIED {Integrity.NOT_STARTED}: {why}{'; ' + advice if advice else ''}"


@dataclass
class Entry:
    name: str
    algo: str  # "md5" or "crc32"
    expected: str  # lowercase hex


@dataclass
class Result:
    name: str
    ok: bool
    detail: str = ""
    cached: str = ""  # When an earlier run verified this file, if it was not read now.


def parse_checksum_file(path: Path) -> list[Entry]:
    """Parse md5sum-style ("<hash> *<name>") and SFV-style ("<name> <crc32>") lists."""
    entries: list[Entry] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    is_sfv = path.suffix.lower() == ".sfv"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if is_sfv:
            parts = line.rsplit(None, 1)
            if len(parts) == 2 and len(parts[1]) == 8:
                entries.append(Entry(Path(parts[0]).name, "crc32", parts[1].lower()))
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 32:
            name = parts[1].lstrip("*").strip()
            entries.append(Entry(Path(name.replace("\\", "/")).name, "md5", parts[0].lower()))
    return entries


def _hash_file(path: Path, algo: str, on_bytes=None) -> str:
    if algo == "md5":
        h = hashlib.md5()
        with open(path, "rb") as f:
            while chunk := f.read(CHUNK):
                h.update(chunk)
                if on_bytes:
                    on_bytes(len(chunk))
        return h.hexdigest()
    crc = 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            crc = zlib.crc32(chunk, crc)
            if on_bytes:
                on_bytes(len(chunk))
    return f"{crc & 0xFFFFFFFF:08x}"


def _record(path, before, manifest, entry, actual):
    try:
        receipts.save(path, before, manifest, entry.algo, entry.expected, actual)
    except OSError:
        pass  # A receipt only saves time later; the check itself is complete.


def previous(root: Path, checksum_files: list[Path], names) -> str | None:
    """Return the oldest time at which unchanged archives passed, if all of them did."""
    try:
        manifest = receipts.manifest_digest(checksum_files)
        entries = {e.name.lower(): e for cf in checksum_files for e in parse_checksum_file(cf)}
    except OSError:
        return None
    times = []
    for name in names:
        entry = entries.get(name.lower())
        record = entry and receipts.find(root / entry.name, manifest, entry.algo, entry.expected)
        if not record:
            return None
        times.append(record["verification_timestamp"])
    return min(times, default=None)


def verify(root: Path, checksum_files: list[Path], threads: int = 4,
           only: set[str] | None = None, progress: bool = True, reuse: bool = False) -> list[Result]:
    """Check the listed archives. ``reuse`` accepts receipts of unchanged files."""
    entries: dict[str, Entry] = {}
    for cf in checksum_files:
        for e in parse_checksum_file(cf):
            entries[e.name.lower()] = e
    if only is not None:
        entries = {k: v for k, v in entries.items() if k in {o.lower() for o in only}}

    try:
        manifest = receipts.manifest_digest(checksum_files)
    except OSError:
        manifest = None
    results: list[Result] = []
    jobs: list[tuple[Entry, Path]] = []
    for e in entries.values():
        p = root / e.name
        if not p.is_file():
            results.append(Result(e.name, False, "missing"))
            continue
        record = receipts.find(p, manifest, e.algo, e.expected) if reuse and manifest else None
        if record:
            results.append(Result(e.name, True, cached=record["verification_timestamp"]))
        else:
            jobs.append((e, p))

    total = sum(p.stat().st_size for _, p in jobs) or 1
    done = 0
    start = time.time()

    cancelled = threading.Event()

    def bump(n: int):
        nonlocal done
        if cancelled.is_set():
            raise InterruptedError("verification cancelled")
        done += n  # approximate across threads; only used for display
        if progress and sys.stderr.isatty():
            pct = 100 * done / total
            rate = done / max(time.time() - start, 1e-6) / 1e6
            sys.stderr.write(f"\rverifying {pct:5.1f}%  {rate:7.1f} MB/s")
            sys.stderr.flush()

    with ThreadPoolExecutor(max_workers=max(1, threads)) as pool:
        before = {e.name: receipts.identity(p) for e, p in jobs}
        futs = {pool.submit(_hash_file, p, e.algo, bump): (e, p) for e, p in jobs}
        try:
            for fut in as_completed(futs):
                e, p = futs[fut]
                actual = fut.result()
                if manifest:
                    _record(p, before[e.name], manifest, e, actual)
                if actual == e.expected:
                    results.append(Result(e.name, True))
                else:
                    results.append(Result(e.name, False, f"{e.algo} mismatch: expected {e.expected}, got {actual}"))
        except BaseException:
            # Without this, leaving the pool would first hash every large file.
            cancelled.set()
            for fut in futs:
                fut.cancel()
            raise
    if progress and sys.stderr.isatty():
        sys.stderr.write("\n")
    return sorted(results, key=lambda r: r.name.lower())
