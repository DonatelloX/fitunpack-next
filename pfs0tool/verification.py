"""Verification through the independent reader."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os

from .errors import VerificationError
from .lifecycle import Control
from .manifest import load_manifest
from .progress import DEFAULT_INTERVAL, Meter
from .reader import Container
from .resources import choose_buffer

STRUCTURAL = "STRUCTURAL_INTEGRITY_VERIFIED"
PAYLOAD = "PAYLOAD_INTEGRITY_VERIFIED"
MANIFEST = "SOURCE_MANIFEST_VERIFIED"


@dataclass
class VerifyResult:
    path: str
    container_size: int
    files: list  # Rows of name, size and SHA-256.
    verified: list
    warnings: list = field(default_factory=list)


def hash_payloads(container, buffer, meter, control, *, whole=None, each=None):
    """Read every payload and return its SHA-256, in entry order."""
    digests = []
    for entry in container.entries:
        meter.start_file(entry.name, entry.size)
        digest = hashlib.sha256()
        control.boundary(meter)
        for chunk in container.chunks(entry, buffer):
            digest.update(chunk)
            if whole is not None:
                whole.update(chunk)
            meter.advance(len(chunk))
            control.boundary(meter)
        meter.finish_file()
        digests.append(digest.hexdigest())
        if each:
            each(entry, digests[-1])
    return digests


def drop_cache(descriptor):
    """Ask the kernel to read back from the disk. Network mounts may ignore it."""
    try:
        os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        pass


def compare_manifest(container, manifest):
    """Check names, order and recorded sizes against a manifest."""
    names = [entry.name for entry in container.entries]
    expected = [file.name for file in manifest.files]
    if names != expected:
        missing = [name for name in expected if name not in set(names)]
        extra = [name for name in names if name not in set(expected)]
        detail = "; ".join(
            f"{label}: {', '.join(map(repr, values[:5]))}"
            for label, values in (("missing", missing), ("unexpected", extra)) if values
        )
        raise VerificationError(f"files differ from the manifest ({detail or 'different order'})")
    for entry, file in zip(container.entries, manifest.files):
        if file.size is not None and file.size != entry.size:
            raise VerificationError(
                f"size of {entry.name!r} is {entry.size}, but the manifest records {file.size}"
            )


def verify(path, *, manifest=None, buffer_size=None, memory_limit=None, control=None,
           on_event=None, progress_interval=DEFAULT_INTERVAL) -> VerifyResult:
    """Check the structure, read all payloads and compare them with a manifest.

    Without reference hashes only the structure can be verified. The computed
    hashes are returned, and prove nothing about the origin of the data.
    """
    control = control or Control()
    reference = load_manifest(manifest) if manifest is not None else None
    meter = Meter("verify", on_event, interval=progress_interval)
    meter.set_state("VERIFYING_STRUCTURE")
    with Container(path) as container:
        before = os.fstat(container.fileno())
        if reference:
            compare_manifest(container, reference)
        meter.set_state("STRUCTURE_VERIFIED")
        meter.total = sum(entry.size for entry in container.entries)
        buffer = bytearray(choose_buffer(buffer_size, memory_limit, len(container.entries)))
        meter.set_state("VERIFYING_PAYLOADS")
        meter.begin("verifying", meter.total, files_total=len(container.entries))
        expected = iter(reference.files if reference else ())

        def compare(entry, digest):
            file = next(expected, None)
            if file and file.sha256 and file.sha256 != digest:
                raise VerificationError(f"SHA-256 of {entry.name!r} differs from the manifest")

        digests = hash_payloads(container, buffer, meter, control, each=compare)
        meter.end()
        after = os.fstat(container.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise VerificationError("container changed during verification")
        verified = [STRUCTURAL]
        if reference and all(file.sha256 for file in reference.files):
            verified.append(PAYLOAD)
            meter.set_state("PAYLOADS_VERIFIED")
            if reference.complete:
                verified.append(MANIFEST)
        result = VerifyResult(
            container.path, container.size,
            [
                {"name": entry.name, "size": entry.size, "sha256": digest}
                for entry, digest in zip(container.entries, digests)
            ],
            verified, list(container.warnings),
        )
    meter.complete()
    meter.set_state("COMPLETED")
    if PAYLOAD in verified:
        meter.set_state("VERIFIED")
    return result
