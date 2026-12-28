"""Streaming, resumable and atomic container creation."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from time import monotonic, time
import uuid

from .errors import ResourceError, SourceError, StateError, UsageError, VerificationError
from .lifecycle import Control, load_checkpoint, locked, sync_directory, write_durably
from .manifest import dump_manifest
from .plan import Plan
from .progress import DEFAULT_INTERVAL, Meter
from .reader import Container
from .resources import check_file_limit, check_space, choose_buffer, safety_margin
from .verification import MANIFEST, PAYLOAD, STRUCTURAL, drop_cache, hash_payloads

CHECKPOINT_SECONDS = 5.0
CHECKPOINT_OVERHEAD = 1 << 20
RENAME_NOREPLACE = 1


@dataclass
class CreateResult:
    path: str
    container_size: int
    files: list
    verified: list
    container_sha256: str | None = None
    resumed_bytes: int = 0
    companions: list = field(default_factory=list)


def required_space(plan: Plan, present=0) -> int:
    """Free bytes needed now. A file being replaced is kept until the end."""
    size = plan.layout.container_size
    return max(size - present, 0) + CHECKPOINT_OVERHEAD + safety_margin(size)


def preflight(plan: Plan, *, overwrite=False, resume=False, write_sha256=False,
              write_manifest=False):
    """Check everything that can be checked without writing."""
    paths = plan.paths
    size = plan.layout.container_size
    for path, wanted in (
        (paths.output, True), (paths.sha256, write_sha256), (paths.manifest, write_manifest),
    ):
        if not wanted or not os.path.lexists(path):
            continue
        if path.is_symlink() or not path.is_file():
            raise StateError(f"destination exists and is not a regular file: {path}")
        if not overwrite and not (resume and paths.checkpoint.exists()):
            raise StateError(f"destination exists: {path}")
    check_file_limit(paths.output, size)
    present = paths.part.stat().st_size if resume and paths.part.is_file() else 0
    if not (resume and paths.checkpoint.exists() and not paths.part.exists() and paths.output.exists()):
        check_space(paths.output, required_space(plan, present))


def create(plan: Plan, *, resume=False, overwrite=False, discard_partial=False,
           buffer_size=None, memory_limit=None, write_sha256=False, write_manifest=False,
           control=None, on_event=None, progress_interval=DEFAULT_INTERVAL,
           checkpoint_interval=CHECKPOINT_SECONDS, max_gap=None) -> CreateResult:
    """Write, verify and publish the planned container."""
    if resume and discard_partial:
        raise UsageError("resume and discard partial data exclude each other")
    control = control or Control()
    meter = Meter("create", on_event, interval=progress_interval, max_gap=max_gap)
    meter.set_state("PLAN_COMPLETED")
    checks = dict(overwrite=overwrite, write_sha256=write_sha256, write_manifest=write_manifest)
    try:
        buffer = bytearray(choose_buffer(buffer_size, memory_limit, len(plan.files)))
        preflight(plan, resume=resume, **checks)
        plan.paths.output.parent.mkdir(parents=True, exist_ok=True)
    except BaseException:
        meter.set_state("PREFLIGHT_FAILED")
        raise
    with locked(plan.paths.lock):
        job = _Creation(plan, buffer, control, meter, checkpoint_interval)
        # Another process may have published between the first check and the lock.
        preflight(plan, resume=resume, **checks)
        job.prepare(resume, discard_partial)
        if not job.published:
            job.write()
        digest = job.verify(hashlib.sha256() if write_sha256 else None)
        if not job.published:
            job.publish(overwrite)
        companions = job.companions(digest, write_manifest)
        job.finish()
    meter.complete()
    meter.set_state("COMPLETED")
    verified = [STRUCTURAL, PAYLOAD] + ([MANIFEST] if plan.manifest_complete else [])
    meter.set_state("VERIFIED")
    return CreateResult(
        str(plan.paths.output), plan.layout.container_size,
        [
            {"name": f.container_name, "size": f.file_size, "sha256": f.computed_hash}
            for f in plan.files
        ],
        verified, digest, job.resumed, companions,
    )


class _Creation:
    def __init__(self, plan, buffer, control, meter, checkpoint_interval):
        self.plan, self.paths, self.files = plan, plan.paths, plan.files
        self.buffer, self.control, self.meter = buffer, control, meter
        self.checkpoint_interval = checkpoint_interval
        self.metadata = plan.layout.metadata
        self.size = plan.layout.container_size
        self.payload = plan.layout.payload_size
        self.operation_id = uuid.uuid4().hex
        self.index = self.offset = 0  # Next source file and position inside it.
        self.hasher = hashlib.sha256()
        self.hashes = []
        self.resumed = 0
        self.published = False
        self.out = None
        self.meter.total = 2 * self.payload

    # Checkpoints

    def _position(self):
        if self.index == len(self.files):
            return self.size
        return self.files[self.index].container_offset + self.offset

    def save(self, *, publishing=False):
        """Record only bytes that have already reached the disk."""
        if self.out is not None:
            os.fsync(self.out.fileno())
        self._store({
            "schema_version": 1,
            "operation_id": self.operation_id,
            "plan_hash": self.plan.plan_hash,
            "manifest_hash": self.plan.manifest_hash,
            "destination_path": str(self.paths.output),
            "temporary_path": str(self.paths.part),
            "expected_container_size": self.size,
            "current_file_index": self.index,
            "current_file_offset": self.offset,
            "current_file_prefix_hash": self.hasher.hexdigest(),
            "committed_output_bytes": self._position() if self.out is not None or publishing else 0,
            "completed_files": self.index,
            "completed_file_hashes": self.hashes,
            "publishing": publishing,
            "last_checkpoint_timestamp": time(),
        })

    def _store(self, record):
        write_durably(
            str(self.paths.checkpoint), json.dumps(record).encode(),
            temporary=str(self.paths.checkpoint_temporary),
        )

    # Phases

    def prepare(self, resume, discard_partial):
        """Continue a matching partial container, or start an empty one."""
        paths = self.paths
        if discard_partial:
            for path in (paths.part, paths.checkpoint):
                if os.path.lexists(path):
                    os.unlink(path)
        record = load_checkpoint(paths.checkpoint) if resume else None
        if record is None:
            if os.path.lexists(paths.part) or os.path.lexists(paths.checkpoint):
                raise StateError(
                    f"partial data exists: {paths.part}; resume it, or discard it explicitly"
                    if not resume else f"partial data without a checkpoint: {paths.part}"
                )
            self.save()
            return
        if record.get("plan_hash") != self.plan.plan_hash:
            raise StateError(
                "the sources, their order or the manifest changed since the checkpoint; "
                "discard the partial data to start again"
            )
        self.operation_id = record.get("operation_id", self.operation_id)
        if paths.part.is_symlink():
            raise StateError(f"partial data is a symbolic link: {paths.part}")
        if record.get("publishing") and paths.output.is_file() and (
            not paths.part.exists() or os.path.samefile(paths.part, paths.output)
        ):
            # Stopped after the publication, before the checkpoint was removed.
            self.hashes = list(record["completed_file_hashes"])
            if os.path.getsize(paths.output) == self.size and len(self.hashes) == len(self.files):
                if paths.part.exists():
                    os.unlink(paths.part)
                self.index, self.published, self.resumed = len(self.files), True, self.payload
                return
            raise StateError("the published file differs from the checkpoint")
        if paths.part.is_file():
            self._check_partial(record)

    def _check_partial(self, record):
        """Re-read the committed bytes and continue from the last verified position."""
        try:
            index, offset = record["current_file_index"], record["current_file_offset"]
            hashes, prefix = record["completed_file_hashes"], record["current_file_prefix_hash"]
            valid = (
                record["committed_output_bytes"] > 0
                and 0 <= index <= len(self.files) and len(hashes) == index
                and 0 <= offset <= (self.files[index].file_size if index < len(self.files) else 0)
            )
        except (KeyError, TypeError):
            raise StateError(f"malformed checkpoint: {self.paths.checkpoint}") from None
        if not valid:
            return
        pieces = [(i, self.files[i].file_size, hashes[i]) for i in range(index)]
        if offset:
            pieces.append((index, offset, prefix))
        total = sum(piece[1] for piece in pieces)
        with open(self.paths.part, "rb", buffering=0) as part:
            drop_cache(part.fileno())
            if part.read(len(self.metadata)) != self.metadata:
                self.meter.message("partial header is damaged; writing from the start")
                return
            self.meter.total += total
            self.meter.set_state("RESUMED")
            self.meter.begin("checking", total, files_total=len(pieces))
            for i, size, expected in pieces:
                self.meter.start_file(self.files[i].container_name, size)
                digest = hashlib.sha256()
                if not self._hash_prefix(part, size, digest) or digest.hexdigest() != expected:
                    self.meter.message(
                        f"partial data of {self.files[i].container_name!r} is damaged; writing it again"
                    )
                    break
                self.meter.finish_file()
                if i < index:
                    self.hashes.append(expected)
                    self.index += 1
                else:
                    self.offset, self.hasher = size, digest
            self.meter.end()
        self.resumed = self._position() - len(self.metadata)

    def _hash_prefix(self, part, size, digest):
        view = memoryview(self.buffer)
        while size:
            count = part.readinto(view[:min(size, len(view))])
            if not count:
                return False
            digest.update(view[:count])
            size -= count
            self.meter.advance(count)
            self.control.boundary(self.meter)
        return True

    def write(self):
        for file, digest in zip(self.files, self.hashes):
            file.computed_hash, file.status = digest, "WRITTEN"
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        with open(os.open(self.paths.part, flags, 0o666), "r+b", buffering=0) as self.out:
            try:
                self._write()
            except OSError as error:
                if error.errno in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
                    raise ResourceError(
                        f"{error.strerror}; the data up to the last checkpoint can be resumed"
                    ) from error
                raise
        self.out = None

    def _write(self):
        self.meter.set_state("WRITING")
        self.meter.begin(
            "writing", self.payload, start=self.resumed,
            files_total=len(self.files), files_done=self.index,
        )
        # Bytes after the verified position were never confirmed.
        if self.index or self.offset:
            self.out.truncate(self._position())
        else:
            self.out.truncate(0)
            self._write_all(self.metadata)
            self.save()
        self.out.seek(self._position())
        saved = monotonic()
        view = memoryview(self.buffer)
        while self.index < len(self.files):
            file = self.files[self.index]
            self.meter.start_file(file.container_name, file.file_size, self.offset)
            with file.open() as source:
                _advise_sequential(source)
                source.seek(self.offset)
                self.control.boundary(self.meter, self.save)
                while self.offset < file.file_size:
                    count = source.readinto(view[:min(file.file_size - self.offset, len(view))])
                    if not count:
                        raise SourceError(f"source became shorter: {file.source_path}")
                    chunk = view[:count]
                    self._write_all(chunk)
                    self.hasher.update(chunk)
                    self.offset += count
                    self.meter.advance(count)
                    self.control.boundary(self.meter, self.save)
                    if monotonic() - saved >= self.checkpoint_interval:
                        self.save()
                        saved = monotonic()
                file.check(os.fstat(source.fileno()))
            digest = self.hasher.hexdigest()
            if file.expected_hash and digest != file.expected_hash:
                raise VerificationError(f"SHA-256 of {file.source_path} differs from the manifest")
            file.computed_hash, file.status = digest, "WRITTEN"
            self.hashes.append(digest)
            self.index, self.offset, self.hasher = self.index + 1, 0, hashlib.sha256()
            self.meter.finish_file()
        self.save()
        drop_cache(self.out.fileno())
        self.meter.end()
        self.meter.set_state("WRITE_COMPLETED")

    def _write_all(self, data):
        view = memoryview(data)
        while view:
            view = view[self.out.write(view):]

    def verify(self, whole):
        """Read the container back through the independent parser."""
        self.meter.set_state("VERIFYING_STRUCTURE")
        path = self.paths.output if self.published else self.paths.part
        with Container(path, max_metadata=max(len(self.metadata), 16)) as container:
            found = [(entry.name, entry.offset, entry.size) for entry in container.entries]
            planned = [(f.container_name, f.container_offset, f.file_size) for f in self.files]
            if found != planned or container.size != self.size:
                raise VerificationError("the written structure differs from the plan")
            self.meter.set_state("STRUCTURE_VERIFIED")
            if whole is not None:
                whole.update(self.metadata)
            self.meter.set_state("VERIFYING_PAYLOADS")
            if self.published:
                self.meter.total = self.payload
            self.meter.begin("verifying", self.payload, files_total=len(self.files))
            expected = iter(zip(self.files, self.hashes))

            def compare(entry, digest):
                file, recorded = next(expected)
                if digest != recorded:
                    raise VerificationError(
                        f"payload of {entry.name!r} was not stored correctly; "
                        "discard the partial data to start again"
                    )
                file.computed_hash, file.status = digest, "VERIFIED"

            hash_payloads(container, self.buffer, self.meter, self.control, whole=whole, each=compare)
        self.meter.end()
        self.meter.set_state("PAYLOADS_VERIFIED")
        return whole.hexdigest() if whole is not None else None

    def publish(self, overwrite):
        for file in self.files:
            file.check()
        self.meter.set_state("PUBLISHING")
        self.save(publishing=True)
        publish_file(self.paths.part, self.paths.output, overwrite=overwrite)
        self.published = True

    def companions(self, digest, write_manifest):
        written = []
        if digest:
            line = f"{digest}  {self.paths.output.name}\n"
            written.append((self.paths.sha256, os.fsencode(line)))
        if write_manifest:
            written.append((self.paths.manifest, dump_manifest(
                (f.container_name, f.file_size, f.computed_hash) for f in self.files
            )))
        for path, data in written:
            write_durably(str(path), data, temporary=str(self.paths.checkpoint_temporary))
        return [str(path) for path, _ in written]

    def finish(self):
        self.paths.checkpoint.unlink()
        sync_directory(self.paths.output.parent)


def _advise_sequential(stream):
    try:
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_SEQUENTIAL)
    except (AttributeError, OSError):
        pass


def publish_file(temporary, destination, *, overwrite):
    """Give a finished file its final name in one step."""
    if overwrite:
        os.replace(temporary, destination)
    else:
        _rename_new(os.fspath(temporary), os.fspath(destination))
    sync_directory(os.path.dirname(destination))


def _rename_new(source, target):
    """Rename without ever replacing an existing file."""
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
    except (AttributeError, OSError):
        code = errno.ENOSYS
    else:
        at_cwd = -100
        if rename(at_cwd, os.fsencode(source), at_cwd, os.fsencode(target), RENAME_NOREPLACE) == 0:
            return
        code = ctypes.get_errno()
    if code == errno.EEXIST:
        raise StateError(f"destination exists: {target}")
    if code not in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP):
        raise OSError(code, os.strerror(code), target)
    # DrvFS has no such rename. A hard link also refuses an existing name.
    try:
        os.link(source, target)
    except FileExistsError:
        raise StateError(f"destination exists: {target}") from None
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EINVAL, errno.EMLINK):
            raise
    else:
        os.unlink(source)
        return
    # No hard links either, as on exFAT: a foreign process could still win here.
    if os.path.lexists(target):
        raise StateError(f"destination exists: {target}")
    os.rename(source, target)
