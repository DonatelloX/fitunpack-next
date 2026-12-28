"""Inspect or restore an oo2rec v7 checkpoint."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import subprocess
from struct import Struct
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .workers import worker
from .workspace import publish


_COUNT = Struct("<i")
_RECORD = Struct("<bi")
_PAYLOAD_SIZE = Struct("<q")
_REQUEST = Struct("<iii")
_RESPONSE = Struct("<I")
_MAX_RECORD = 32 << 20
LIBRARY_NAME = "oo2core_7_win64.dll"
_LIBRARY_DIGEST = "6f5d41a7892ea6b2db420f2458dad2f84a63901c9a93ce9497337b16c195f457"
_CODECS = {"doodle9ka": 8, "doodle9ma": 9}


@dataclass(frozen=True)
class Prefix:
    literal_blocks: int
    literal_bytes: int
    next_offset: int
    records: int
    payload_size: int


def _read(stream, field):
    position = stream.tell()
    data = stream.read(field.size)
    if len(data) != field.size:
        raise ArchiveError(f"truncated oo2rec field at offset {position}")
    return field.unpack(data)


def inspect_prefix(path):
    """Find the first record-bearing block without copying the stage data."""
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        blocks = size = 0

        while True:
            position = stream.tell()
            count, = _read(stream, _COUNT)
            if count == -1:
                if stream.tell() != end:
                    raise ArchiveError("data follows the oo2rec end marker")
                return Prefix(blocks, size, position, 0, 0)
            if count < 0:
                raise ArchiveError(f"invalid oo2rec record count at offset {position}")
            if count:
                table_size = count * _RECORD.size
                if table_size + _PAYLOAD_SIZE.size > end - stream.tell():
                    raise ArchiveError(f"truncated oo2rec record table at offset {position}")
                stream.seek(table_size, 1)
                payload_size, = _read(stream, _PAYLOAD_SIZE)
                if not 0 <= payload_size <= end - stream.tell():
                    raise ArchiveError(f"invalid oo2rec payload size at offset {position}")
                return Prefix(blocks, size, position, count, payload_size)
            literal_size, = _read(stream, _COUNT)
            if not 0 <= literal_size <= end - stream.tell():
                raise ArchiveError(f"invalid oo2rec literal size at offset {position}")
            stream.seek(literal_size, 1)
            blocks += 1
            size += literal_size


def _write(output, data):
    remaining = memoryview(data)
    while remaining:
        written = output.write(remaining)
        if not written:
            raise ArchiveError("could not write oo2rec output")
        remaining = remaining[written:]


def _copy_literal(stream, output, size):
    while size:
        try:
            copied = os.copy_file_range(stream.fileno(), output.fileno(), size)
        except OSError as error:
            if error.errno not in {errno.EXDEV, errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL}:
                raise
            data = stream.read(min(size, 4 << 20))
            copied = len(data)
            _write(output, data)
        if not copied:
            raise ArchiveError("truncated oo2rec literal data")
        size -= copied


def _restore_blocks(stream, output, end, compress, progress=None):
    """Reinsert the recompressed records between their original literal gaps."""
    records_written = 0
    while True:
        position = stream.tell()
        count, = _read(stream, _COUNT)
        if count == -1:
            if stream.tell() != end:
                raise ArchiveError("data follows the oo2rec end marker")
            return records_written
        if not 0 <= count <= (end - stream.tell()) // _RECORD.size:
            raise ArchiveError(f"invalid oo2rec record count at offset {position}")
        table = stream.tell()
        payload = table
        if count:
            stream.seek(count * _RECORD.size, 1)
            pending, = _read(stream, _PAYLOAD_SIZE)
            if not count <= pending <= end - stream.tell():
                raise ArchiveError(f"invalid oo2rec payload size at offset {position}")
            payload = stream.tell()
            payload_end = payload + pending
            stream.seek(payload_end)
        for index in range(count + 1):
            literal, = _read(stream, _COUNT)
            if not 0 <= literal <= end - stream.tell():
                raise ArchiveError(f"invalid oo2rec literal size at offset {stream.tell() - 4}")
            _copy_literal(stream, output, literal)
            if index == count:
                break
            next_gap = stream.tell()
            stream.seek(table + index * _RECORD.size)
            level, size = _read(stream, _RECORD)
            if not 0 < size <= min(_MAX_RECORD, payload_end - payload):
                raise ArchiveError(f"invalid oo2rec record size at offset {payload}")
            stream.seek(payload)
            raw = stream.read(size)
            if len(raw) != size:
                raise ArchiveError(f"truncated oo2rec record at offset {payload}")
            _write(output, compress(level, raw))
            records_written += 1
            payload += size
            stream.seek(next_gap)
        if count and payload != payload_end:
            raise ArchiveError(f"oo2rec record sizes do not cover the payload at offset {position}")
        if progress:
            progress(stream.tell(), output.tell())


def checked_library(library):
    with library.open("rb") as stream:
        dll = stream.read(1 << 20)
    if hashlib.sha256(dll).hexdigest() != _LIBRARY_DIGEST:
        raise ArchiveError("unsupported oo2rec Oodle 7 library version")
    return dll


@contextmanager
def oodle_compressor(library, temporary):
    """Provide one persistent, pinned Oodle 7 worker for a restoration stage."""
    dll = checked_library(library)
    bridge = worker("oodle7")
    pinned = temporary / library.name
    pinned.write_bytes(dll)
    with subprocess.Popen([bridge, pinned], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def compress(codec, level, data):
            try:
                process.stdin.write(_REQUEST.pack(codec, level, len(data)))
                process.stdin.write(data)
                process.stdin.flush()
                header = process.stdout.read(_RESPONSE.size)
                if len(header) != _RESPONSE.size:
                    raise ArchiveError("truncated Oodle 7 output length")
                length, = _RESPONSE.unpack(header)
                if not 0 < length <= len(data) * 2 + 65536:
                    raise ArchiveError("invalid Oodle 7 output length")
                output = process.stdout.read(length)
                if len(output) != length:
                    raise ArchiveError("truncated Oodle 7 output")
                return output
            except (OSError, ArchiveError) as error:
                raise ArchiveError(f"Oodle 7 compression failed: {error}") from error

        try:
            yield compress
            process.stdin.close()
            if status := process.wait():
                raise ArchiveError(f"Oodle 7 worker failed (exit {status})")
        finally:
            if process.poll() is None:
                process.terminate()


def restore(path, destination, method, library, *, progress=None):
    """Restore a checkpoint using the matching Oodle 7 DLL supplied by its installer."""
    with TemporaryDirectory(prefix="stage-decoder-oo2rec-", dir=destination.parent) as tmp:
        temporary = Path(tmp)
        staged = temporary / "stage.bin"
        with oodle_compressor(library, temporary) as compress:
            with path.open("rb", buffering=0) as stream, staged.open("xb", buffering=0) as output:
                end = stream.seek(0, 2)
                stream.seek(0)
                count = _restore_blocks(
                    stream, output, end, lambda level, data: compress(_CODECS[method], level, data),
                    progress,
                )
        publish(staged, destination)
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--restore", type=Path, metavar="OUTPUT")
    parser.add_argument("--method", choices=_CODECS)
    parser.add_argument("--oodle", type=Path, metavar="DLL")
    args = parser.parse_args(argv)
    if args.restore and not (args.method and args.oodle):
        parser.error("--restore requires --method and --oodle")
    if not args.restore and (args.method or args.oodle):
        parser.error("--method and --oodle require --restore")
    try:
        if args.restore:
            records = restore(args.stage, args.restore, args.method, args.oodle)
            print(f"{args.method}: restored {records} Oodle records")
            return 0
        prefix = inspect_prefix(args.stage)
    except (ArchiveError, OSError) as error:
        parser.exit(3, f"error: {error}\n")
    print(f"oo2rec literal prefix: {prefix.literal_blocks} blocks, {prefix.literal_bytes} bytes")
    if prefix.records:
        print(
            f"first record-bearing block at {prefix.next_offset}: "
            f"{prefix.records} records, declared payload {prefix.payload_size} bytes"
        )
    else:
        print(f"oo2rec end marker at {prefix.next_offset}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
