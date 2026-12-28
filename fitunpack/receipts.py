"""Saved results of archive checksum passes.

A receipt describes one archive file and one checksum list. Any change to
either makes it useless. It never replaces a check unless the user asks, and
the CRCs of extracted files are always verified.
"""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from .workspace import write_json

SCHEMA = 1


def folder():
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    return Path(base) / "fitunpack/receipts"


def identity(path):
    """Everything that changes when the file is replaced or rewritten."""
    stat = Path(path).stat()
    return {
        "archive_path": str(Path(path).resolve()), "archive_size": stat.st_size,
        "archive_mtime_ns": stat.st_mtime_ns,
        "archive_identity": f"{stat.st_dev}:{stat.st_ino}:{stat.st_ctime_ns}",
    }


def manifest_digest(paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        data = Path(path).read_bytes()
        digest.update(f"{path.name}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()


def _location(path):
    return folder() / f"{hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:32]}.json"


def save(path, before, manifest, algorithm, expected, computed):
    """Record one result. Return False if the archive changed while it was read."""
    if identity(path) != before:
        return False
    target = _location(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_json(target, {
        "schema": SCHEMA, "manifest_sha256": manifest, **before, "algorithm": algorithm,
        "computed_checksum": computed, "expected_checksum": expected,
        "verification_timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "verification_result": "VERIFIED" if computed == expected else "FAILED",
    })
    return True


def find(path, manifest, algorithm, expected):
    """Return the receipt that still describes this archive and list, or None."""
    try:
        record = json.loads(_location(path).read_text(encoding="utf-8"))
        current = identity(path)
    except (OSError, ValueError):
        return None
    wanted = {
        **current, "schema": SCHEMA, "manifest_sha256": manifest, "algorithm": algorithm,
        "expected_checksum": expected, "computed_checksum": expected, "verification_result": "VERIFIED",
    }
    if not isinstance(record, dict) or any(record.get(key) != value for key, value in wanted.items()):
        return None
    return record if isinstance(record.get("verification_timestamp"), str) else None
