"""Read FreeArc control blocks natively; payload codecs are not implemented here."""

from __future__ import annotations

import errno
import time
import lzma
import os
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SIGNATURE = b"ArC\x01"
STANDARD_POLYNOMIAL = 0xEDB88320
# Recovered from the supplied unarc.dll's FUN_61090b44; see docs/native-decoder.md.
MKW_POLYNOMIAL = 0x0895171B
MAX_METADATA = 32 * 1024 * 1024


class ArchiveError(ValueError):
    pass


@lru_cache(maxsize=2)
def _crc_table(polynomial: int) -> tuple[int, ...]:
    table = []
    for value in range(256):
        for _ in range(8):
            value = (value >> 1) ^ (polynomial if value & 1 else 0)
        table.append(value)
    return tuple(table)


def checksum(data: bytes, polynomial: int, previous: int = 0) -> int:
    table = _crc_table(polynomial)
    value = previous ^ 0xFFFFFFFF
    for byte in data:
        value = (value >> 8) ^ table[(value ^ byte) & 255]
    return value ^ 0xFFFFFFFF


class Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        end = self.pos + size
        if size < 0 or end > len(self.data):
            raise ArchiveError("truncated FreeArc metadata")
        result = self.data[self.pos : end]
        self.pos = end
        return result

    def integer(self) -> int:
        first = self.take(1)[0]
        if first == 255:
            return int.from_bytes(self.take(8), "little")
        size = 1
        while first & (1 << (size - 1)):
            size += 1
        return int.from_bytes(bytes([first]) + self.take(size - 1), "little") >> size

    def count(self) -> int:
        value = self.integer()
        if value > len(self.data) - self.pos:
            raise ArchiveError("invalid FreeArc metadata count")
        return value

    def string(self, encoding: str = "ascii") -> str:
        end = self.data.find(b"\0", self.pos)
        if end < 0:
            raise ArchiveError("unterminated FreeArc method")
        try:
            return self.take(end - self.pos + 1)[:-1].decode(encoding)
        except UnicodeDecodeError as error:
            raise ArchiveError("non-ASCII FreeArc method") from error

    def u32(self) -> int:
        return int.from_bytes(self.take(4), "little")


@dataclass(frozen=True)
class ArchiveEntry:
    path: str
    size: int
    is_directory: bool
    crc: int


@dataclass(frozen=True)
class DataBlock:
    entries: int
    method: str
    offset: int
    packed_size: int
    files: tuple[ArchiveEntry, ...] = ()


@dataclass(frozen=True)
class ArchiveInfo:
    polynomial: int
    blocks: tuple[DataBlock, ...]


def _lzma_decoder(method: str, unpacked: int) -> lzma.LZMADecompressor:
    """Read FreeArc's method string, such as ``lzma:mfbt4:d1m`` or ``lzma:1mb:normal:bt4:32``.

    Only lc, lp and pb change the decoder: the other fields tune the encoder. No match
    reaches back further than the output, so the output size bounds the dictionary.
    """
    bits = {"lc": 3, "lp": 0, "pb": 2}
    for field in method.split(":")[1:]:
        name, value = field[:2], field[2:]
        if name in bits:
            if not (value.isascii() and value.isdigit()):
                raise ArchiveError(f"unsupported metadata compression: {method}")
            bits[name] = int(value)
    try:
        return lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[{"id": lzma.FILTER_LZMA1, "dict_size": max(1 << 20, unpacked), **bits}],
        )
    except (lzma.LZMAError, OverflowError, ValueError) as error:
        raise ArchiveError(f"unsupported metadata compression: {method}") from error


def _control_block(
    stream,
    position: int,
    packed: int,
    unpacked: int,
    method: str,
    expected: int,
    polynomial: int,
    limit: int,
) -> Reader:
    if (
        position < 0
        or packed <= 0
        or unpacked <= 0
        or position + packed > limit
        or max(packed, unpacked) > MAX_METADATA
    ):
        raise ArchiveError("invalid or oversized FreeArc control block")
    stream.seek(position)
    data = stream.read(packed)
    if len(data) != packed:
        raise ArchiveError("truncated FreeArc control block")
    if method == "storing":
        result = data
    elif method.split(":")[0] == "lzma":
        decoder = _lzma_decoder(method, unpacked)
        try:
            result = decoder.decompress(data, max_length=unpacked + 1)
        except lzma.LZMAError as error:
            raise ArchiveError("invalid FreeArc LZMA control block") from error
        if not decoder.eof or decoder.unused_data:
            raise ArchiveError("incomplete or oversized FreeArc LZMA control block")
    else:
        raise ArchiveError(f"unsupported metadata compression: {method}")
    if len(result) != unpacked or checksum(result, polynomial) != expected:
        raise ArchiveError("FreeArc control block size/checksum mismatch")
    return Reader(result)


def inspect_archive(path: Path, *, file_records: bool = False) -> ArchiveInfo:
    """Validate footer/directory checksums and report declared payload methods.

    This does not execute helpers, decompress payloads, or verify per-file CRCs.
    """
    blocks = []
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 4096))
        tail = stream.read(4096)
        index = tail.rfind(SIGNATURE)
        if index < 0 or len(tail) - index < 8:
            stream.seek(0)
            if stream.read(4) == SIGNATURE:
                raise ArchiveError(
                    "FreeArc footer descriptor not found: the archive starts correctly but "
                    f"its end is missing after {size} bytes (incomplete copy or download)"
                )
            raise ArchiveError("FreeArc footer descriptor not found")
        descriptor = tail[index:]
        expected = int.from_bytes(descriptor[-4:], "little")
        polynomial = next(
            (
                p
                for p in (STANDARD_POLYNOMIAL, MKW_POLYNOMIAL)
                if checksum(descriptor[:-4], p) == expected
            ),
            None,
        )
        if polynomial is None:
            raise ArchiveError(
                "FreeArc descriptor checksum mismatch (corrupt or unsupported variant)"
            )
        reader = Reader(descriptor[4:-4])
        if reader.integer() != 4:
            raise ArchiveError("expected FreeArc footer descriptor")
        method = reader.string()
        unpacked, packed, expected = reader.integer(), reader.integer(), reader.u32()
        if reader.pos != len(reader.data):
            raise ArchiveError("unexpected footer descriptor data")
        descriptor_pos = max(0, size - 4096) + index
        footer_pos = descriptor_pos - packed
        footer = _control_block(
            stream,
            footer_pos,
            packed,
            unpacked,
            method,
            expected,
            polynomial,
            descriptor_pos,
        )
        directory_found = False
        for _ in range(footer.count()):
            kind, method = footer.integer(), footer.string()
            distance, unpacked, packed = (
                footer.integer(),
                footer.integer(),
                footer.integer(),
            )
            expected = footer.u32()
            if kind != 3:
                continue
            directory_found = True
            directory_pos = footer_pos - distance
            directory = _control_block(
                stream,
                directory_pos,
                packed,
                unpacked,
                method,
                expected,
                polynomial,
                footer_pos,
            )
            count = directory.count()
            entries = [directory.integer() for _ in range(count)]
            if sum(entries) > len(directory.data) - directory.pos:
                raise ArchiveError("invalid FreeArc entry count")
            methods = [directory.string() for _ in range(count)]
            offsets = [directory.integer() for _ in range(count)]
            sizes = [directory.integer() for _ in range(count)]
            files = []
            if file_records:
                total = sum(entries)
                dirs = [directory.string("utf-8") for _ in range(directory.count())]
                names = [directory.string("utf-8") for _ in range(total)]
                parents = [directory.integer() for _ in range(total)]
                lengths = [directory.integer() for _ in range(total)]
                directory.take(total * 4)  # Original modification times.
                flags = directory.take(total)
                crcs = [directory.u32() for _ in range(total)]
                # The supplied 0.67 directory includes a final zero extension marker.
                if directory.take(len(directory.data) - directory.pos) not in (
                    b"",
                    b"\0",
                ):
                    raise ArchiveError("unexpected FreeArc file metadata")
                for name, parent, length, flag, crc in zip(
                    names, parents, lengths, flags, crcs
                ):
                    if parent >= len(dirs) or flag not in (0, 1) or (flag and length):
                        raise ArchiveError("invalid FreeArc file metadata")
                    name = name.replace("\\", "/")
                    folder = dirs[parent].replace("\\", "/")
                    combined = folder + "/" + name if folder else name
                    relative = PurePosixPath(combined)
                    if (
                        not name
                        or "/" in name
                        or ":" in combined
                        or relative.is_absolute()
                        or ".." in relative.parts
                        or not relative.parts
                    ):
                        raise ArchiveError("unsafe FreeArc filename")
                    files.append(ArchiveEntry(str(relative), length, bool(flag), crc))
            file_offset = 0
            for length, method, distance, packed in zip(
                entries, methods, offsets, sizes
            ):
                position = directory_pos - distance
                if position < 0 or position + packed > directory_pos:
                    raise ArchiveError("invalid FreeArc data block range")
                block_files = tuple(files[file_offset : file_offset + length])
                blocks.append(DataBlock(length, method, position, packed, block_files))
                file_offset += length
        if not directory_found:
            raise ArchiveError("FreeArc directory not found")
    return ArchiveInfo(polynomial, tuple(blocks))


def write_all(output, data):
    """Write all of ``data`` to an unbuffered file, also when the kernel is short of memory.

    On WSL2 a write to a Windows drive needs 64 KiB of contiguous kernel memory
    and can fail with ENOMEM while RAM is free. Smaller writes need less.
    """
    view, limit, failures = memoryview(data), len(data), 0
    while view:
        try:
            written = output.write(view[:limit])
        except OSError as error:
            failures += 1
            if error.errno != errno.ENOMEM or failures > 20:
                raise
            limit = 16 * 1024
            time.sleep(min(failures - 1, 5))
            continue
        if not written:
            raise ArchiveError("could not write the output file")
        view, failures = view[written:], 0


class SegmentReader:
    """Read consecutive ``(path, offset, length)`` spans as a single stream."""

    def __init__(self, segments):
        self.segments = [segment for segment in segments if segment[2]]
        self.size = sum(length for _, _, length in self.segments)
        self._stream, self._remaining = None, 0

    def read(self, size):
        if not self._remaining:
            self.close()
            if not self.segments:
                return b""
            path, offset, self._remaining = self.segments.pop(0)
            self._stream = path.open("rb")
            self._stream.seek(offset)
        data = self._stream.read(min(size, self._remaining))
        if not data:
            raise ArchiveError("truncated decoded solid stream")
        self._remaining -= len(data)
        return data

    def close(self):
        if self._stream:
            self._stream.close()
            self._stream = None


def _whole_file(segments, entries, archive):
    """Return the decoded file when one nonempty entry covers all of it."""
    segments = [segment for segment in segments if segment[2]]
    if len(segments) != 1 or sum(entry.size > 0 for entry in entries) != 1:
        return None
    path, offset, length = segments[0]
    if path == archive or path.is_symlink() or offset or path.stat().st_size != length:
        return None
    return path


def extract_solid(
    archive: Path, solid, destination: Path, *, crc_update=checksum, on_bytes=None
) -> None:
    """Split a decoded solid stream into a fresh directory, checking every file.

    ``solid`` is a path or a list of ``(path, offset, length)`` spans, so
    several decoded blocks need no intermediate concatenation.
    """
    info = inspect_archive(archive, file_records=True)
    entries = [entry for block in info.blocks for entry in block.files]
    segments = [(solid, 0, solid.stat().st_size)] if isinstance(solid, Path) else list(solid)
    stream = SegmentReader(segments)
    if stream.size != sum(entry.size for entry in entries):
        raise ArchiveError("decoded solid stream length does not match archive")
    whole = _whole_file(segments, entries, archive)
    destination.mkdir(mode=0o700)  # Refuse existing trees, including symlinks.
    try:
        for entry in entries:
            target = destination / entry.path
            if entry.is_directory:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            remaining, crc = entry.size, 0
            linked = False
            if whole and entry.size:
                try:
                    os.link(whole, target)
                    target.chmod(0o644)
                    linked = True
                except FileExistsError:
                    raise
                except OSError:
                    target.unlink(missing_ok=True)
            output = None if linked else target.open("xb", buffering=0)
            try:
                while remaining:
                    data = stream.read(min(remaining, 1024 * 1024))
                    if not data:
                        raise ArchiveError("truncated decoded solid stream")
                    if output:
                        write_all(output, data)
                    crc = crc_update(data, info.polynomial, crc)
                    remaining -= len(data)
                    if on_bytes:
                        on_bytes(len(data))
                if output:
                    output.close()
                if crc != entry.crc:
                    raise ArchiveError(f"decoded file checksum mismatch: {entry.path}")
            except BaseException:
                if output:
                    output.close()
                target.unlink(missing_ok=True)
                raise
    finally:
        stream.close()


def verify_file(path: Path, entry, polynomial: int, *, crc_update=checksum, on_bytes=None) -> bool:
    """Check one extracted file against its archive record."""
    if path.stat().st_size != entry.size:
        return False
    crc = 0
    with path.open("rb") as stream:
        while data := stream.read(4 << 20):
            crc = crc_update(data, polynomial, crc)
            if on_bytes:
                on_bytes(len(data))
    return crc == entry.crc
