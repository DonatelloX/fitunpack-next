"""Versioned, general-purpose file manifests."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re

from .errors import ManifestError

SCHEMA_VERSION = 1
MAX_MANIFEST_SIZE = 64 << 20


@dataclass(frozen=True)
class ManifestFile:
    source: str
    name: str
    size: int | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class Manifest:
    files: tuple
    digest: str  # SHA-256 of the manifest document.

    @property
    def complete(self) -> bool:
        """True when every file has a reference size and hash."""
        return all(file.size is not None and file.sha256 for file in self.files)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ManifestError("duplicate key in manifest")
    return result


def parse_manifest(data: bytes) -> Manifest:
    try:
        document = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as error:
        raise ManifestError(f"manifest is not valid JSON: {error}") from None
    if not isinstance(document, dict):
        raise ManifestError("manifest must be a JSON object")
    version = document.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise ManifestError(f"unsupported schema_version: {version!r}")
    if document.get("format") != "pfs0":
        raise ManifestError(f"unsupported format: {document.get('format')!r}")
    # A misspelled key must not silently disable a check.
    unknown = set(document) - {"schema_version", "format", "files"}
    if unknown or not isinstance(document.get("files"), list):
        raise ManifestError(f"unknown keys {sorted(unknown)}" if unknown else "files must be a list")
    return Manifest(
        tuple(_file(index, item) for index, item in enumerate(document["files"])),
        hashlib.sha256(data).hexdigest(),
    )


def _file(index, item):
    where = f"files[{index}]"
    if not isinstance(item, dict) or set(item) - {"source", "name", "size", "sha256"}:
        raise ManifestError(f"{where} must hold only source, name, size and sha256")
    source = item.get("source")
    if not isinstance(source, str) or not source or "\0" in source:
        raise ManifestError(f"{where}.source must be a path")
    name = item.get("name", source.rsplit("/", 1)[-1])
    if not isinstance(name, str) or not name:
        raise ManifestError(f"{where}.name must be a file name")
    size, digest = item.get("size"), item.get("sha256")
    if size is not None and (type(size) is not int or size < 0):
        raise ManifestError(f"{where}.size must be a non-negative integer")
    if digest is not None and (
        not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
    ):
        raise ManifestError(f"{where}.sha256 must have 64 hexadecimal digits")
    return ManifestFile(source, name, size, digest.lower() if digest else None)


def load_manifest(path) -> Manifest:
    with open(path, "rb") as stream:
        data = stream.read(MAX_MANIFEST_SIZE + 1)
    if len(data) > MAX_MANIFEST_SIZE:
        raise ManifestError("manifest is too large")
    return parse_manifest(data)


def dump_manifest(files) -> bytes:
    """Serialize ``(name, size, sha256)`` rows; sources are the names themselves."""
    document = {
        "schema_version": SCHEMA_VERSION,
        "format": "pfs0",
        "files": [
            {"source": name, "name": name, "size": size, "sha256": digest}
            for name, size, digest in files
        ],
    }
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
