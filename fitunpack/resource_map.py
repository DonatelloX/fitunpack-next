"""Bounded parser and assembler for NCA resource maps and literal corrections."""

from dataclasses import dataclass
from pathlib import PureWindowsPath
import struct

from .arc import ArchiveError

MAX_MAP_BYTES = 2 << 20
MAX_RECORDS = 100_000
MAX_OUTPUT = 8 << 30


@dataclass(frozen=True)
class Resource:
    path: str
    offset: int


def _bounded_read(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ArchiveError(f"{path.name}: metadata exceeds {limit} bytes")
    return data


def read_resource_map(path):
    data = _bounded_read(path, MAX_MAP_BYTES)
    if len(data) < 4:
        raise ArchiveError("truncated resource map header")
    count, = struct.unpack_from("<I", data)
    if not 0 < count <= MAX_RECORDS:
        raise ArchiveError("invalid resource map entry count")
    entries = []
    pos = 4
    for _ in range(count):
        end = data.find(b"\0", pos, pos + 261)
        if end < 0 or end + 9 > len(data):
            raise ArchiveError("truncated resource map entry")
        try:
            name = PureWindowsPath(data[pos:end].decode("ascii"))
        except UnicodeDecodeError as error:
            raise ArchiveError("non-ASCII resource path") from error
        if (
            name.is_absolute() or name.drive or len(name.parts) < 2
            or name.parts[0].lower() != "temp" or ".." in name.parts
            or any(":" in part for part in name.parts)
        ):
            raise ArchiveError(f"unsafe resource path: {name}")
        offset, = struct.unpack_from("<Q", data, end + 1)
        if offset >= MAX_OUTPUT:
            raise ArchiveError("resource map offset exceeds profile limit")
        entries.append(Resource(name.as_posix(), offset))
        pos = end + 9
    if pos != len(data):
        raise ArchiveError("trailing bytes in resource map")
    entries.sort(key=lambda item: item.offset)
    if len({item.offset for item in entries}) != count:
        raise ArchiveError("duplicate resource offset")
    return entries


def read_literal_patch(path):
    data = _bounded_read(path, MAX_MAP_BYTES)
    if len(data) < 8:
        raise ArchiveError("truncated x2 size")
    size, = struct.unpack_from("<Q", data)
    if not 0 < size <= MAX_OUTPUT:
        raise ArchiveError("invalid x2 output size")
    patches = []
    pos = 8
    previous_end = 0
    while pos < len(data):
        if len(data) - pos < 9:
            raise ArchiveError("truncated x2 record")
        offset, length = struct.unpack_from("<QB", data, pos)
        pos += 9
        length = length or 256
        if offset < previous_end or offset + length > size:
            raise ArchiveError("overlapping or out-of-range x2 record")
        if pos + length > len(data):
            raise ArchiveError("truncated x2 literal")
        patches.append((offset, data[pos:pos + length]))
        previous_end = offset + length
        pos += length
    return size, patches


def _copy_gap(gaps, output, length):
    while length:
        data = gaps.read(min(4 << 20, length))
        if not data:
            raise ArchiveError("truncated resource gap data")
        output.write(data)
        length -= len(data)


def assemble_resources(output, gaps, resources, size, patches, *, progress=None):
    """Write resources at mapped offsets and fill the remaining spans from gaps.

    Each resource supplies a source path, its final byte length, and the number
    of trailing zero bytes required by the verified encoder profile.
    """
    milestone = 256 << 20
    for offset, path, length, padding in resources:
        gap = offset - output.tell()
        if gap < 0 or offset + length + padding > size:
            raise ArchiveError(f"resource overlaps another span: {path.name}")
        _copy_gap(gaps, output, gap)
        with path.open("rb") as stream:
            _copy_gap(stream, output, length)
            if stream.read(1):
                raise ArchiveError(f"resource size changed: {path.name}")
        output.write(bytes(padding))
        if progress and output.tell() >= milestone:
            progress(output.tell())
            milestone = output.tell() + (256 << 20)
    _copy_gap(gaps, output, size - output.tell())
    if gaps.read(1):
        raise ArchiveError("unused resource gap bytes")
    for offset, data in patches:
        output.seek(offset)
        output.write(data)
    output.seek(0)
