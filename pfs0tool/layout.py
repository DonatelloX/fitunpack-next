"""Deterministic PFS0 layout and header serialization (writer side only).

The reader deliberately does not import this module: both sides implement the
public format description on their own, so one checks the other.

    0x00  magic "PFS0", u32 entry count, u32 string table size, u32 zero
    0x10  entries: u64 offset, u64 size, u32 name offset, u32 zero
    ....  string table: NUL-terminated names, zero padded to 0x20 bytes
    ....  file data; entry offsets are relative to this position
"""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .errors import SourceError

HEADER = struct.Struct("<4sIII")
ENTRY = struct.Struct("<QQII")
STRING_TABLE_ALIGNMENT = 0x20
MAX_U32 = (1 << 32) - 1
# File systems and most readers use signed 64-bit positions.
MAX_POSITION = (1 << 63) - 1
MAX_NAME_BYTES = 255


def encode_name(name: str) -> bytes:
    """Return the stored form of a name that is safe to extract as one file."""
    try:
        raw = name.encode("utf-8")
    except UnicodeEncodeError:
        raise SourceError(f"name is not valid Unicode: {name!r}") from None
    if not raw or name in (".", "..") or "/" in name or "\\" in name:
        raise SourceError(f"name is not a plain file name: {name!r}")
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise SourceError(f"name contains control characters: {name!r}")
    if len(raw) > MAX_NAME_BYTES:
        raise SourceError(f"name is longer than {MAX_NAME_BYTES} bytes: {name!r}")
    return raw


@dataclass(frozen=True)
class Layout:
    metadata: bytes
    offsets: tuple  # Relative to the end of the metadata.
    payload_size: int

    @property
    def container_size(self) -> int:
        return len(self.metadata) + self.payload_size


def build_layout(files) -> Layout:
    """Place ``(name, size)`` pairs one after the other, in the given order."""
    names, entries, offsets = bytearray(), bytearray(), []
    position = 0
    seen, folded = set(), {}
    for name, size in files:
        raw = encode_name(name)
        if name in seen:
            raise SourceError(f"duplicate name: {name!r}")
        other = folded.setdefault(name.casefold(), name)
        if other != name:
            raise SourceError(f"names differ only by case: {other!r} and {name!r}")
        seen.add(name)
        if size < 0 or position + size > MAX_POSITION:
            raise SourceError(f"size of {name!r} overflows the container")
        if len(names) > MAX_U32:
            raise SourceError("string table exceeds 32 bits")
        entries += ENTRY.pack(position, size, len(names), 0)
        offsets.append(position)
        names += raw + b"\0"
        position += size
    names += bytes(-len(names) % STRING_TABLE_ALIGNMENT)
    if len(names) > MAX_U32 or len(offsets) > MAX_U32:
        raise SourceError("too many files for one container")
    metadata = HEADER.pack(b"PFS0", len(offsets), len(names), 0) + entries + names
    if len(metadata) + position > MAX_POSITION:
        raise SourceError("container size overflows 63 bits")
    return Layout(bytes(metadata), tuple(offsets), position)
