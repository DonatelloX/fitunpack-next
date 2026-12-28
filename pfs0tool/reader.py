"""PFS0 parser, independent of the serializer in ``layout``."""

from __future__ import annotations

from dataclasses import dataclass
import os

from .errors import FormatError

# The metadata is held in memory, so a hostile header cannot choose its size.
MAX_METADATA = 64 << 20


@dataclass(frozen=True)
class Entry:
    name: str
    offset: int  # Absolute position in the container.
    size: int


def _number(data, start, length):
    return int.from_bytes(data[start:start + length], "little")


class Container:
    """A validated container. Every entry lies inside the file, without overlaps."""

    def __init__(self, path, *, max_metadata=MAX_METADATA):
        self.path = os.fspath(path)
        self.warnings = []
        self._stream = open(self.path, "rb", buffering=0)
        try:
            self._parse(max_metadata)
        except BaseException:
            self._stream.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.close()

    def close(self):
        self._stream.close()

    def fileno(self):
        return self._stream.fileno()

    def _exactly(self, count):
        data = bytearray()
        while len(data) < count:
            part = self._stream.read(count - len(data))
            if not part:
                raise FormatError("truncated metadata")
            data += part
        return bytes(data)

    def _parse(self, max_metadata):
        self.size = os.fstat(self._stream.fileno()).st_size
        if self.size < 16:
            raise FormatError("file is smaller than a PFS0 header")
        head = self._exactly(16)
        if head[:4] != b"PFS0":
            raise FormatError("magic is not PFS0")
        count, table_size = _number(head, 4, 4), _number(head, 8, 4)
        if _number(head, 12, 4):
            self.warnings.append("reserved header field is not zero")
        self.string_table_size = table_size
        self.metadata_size = 16 + count * 24 + table_size
        if self.metadata_size > self.size:
            raise FormatError("entries and string table exceed the file")
        if self.metadata_size > max_metadata:
            raise FormatError(
                f"metadata of {self.metadata_size} bytes exceeds the limit of {max_metadata}"
            )
        records, table = self._exactly(count * 24), self._exactly(table_size)
        entries, seen = [], set()
        for index in range(count):
            base = index * 24
            offset, size = _number(records, base, 8), _number(records, base + 8, 8)
            name = self._name(table, _number(records, base + 16, 4), index)
            if _number(records, base + 20, 4):
                self.warnings.append(f"reserved field of entry {index} is not zero")
            if name in seen:
                raise FormatError(f"duplicate name: {name!r}")
            seen.add(name)
            start = self.metadata_size + offset
            # Python integers do not wrap, so this also rejects 64-bit overflow.
            if start + size > self.size:
                raise FormatError(f"payload of {name!r} exceeds the container")
            entries.append(Entry(name, start, size))
        self.entries = tuple(entries)
        self._check_coverage()
        if len({name.casefold() for name in seen}) != len(seen):
            self.warnings.append("some names differ only by case")

    @staticmethod
    def _name(table, start, index):
        end = table.find(b"\0", start) if start < len(table) else -1
        if end < 0:
            raise FormatError(f"name of entry {index} is outside the string table or unterminated")
        try:
            name = table[start:end].decode("utf-8")
        except UnicodeDecodeError:
            raise FormatError(f"name of entry {index} is not UTF-8") from None
        if name in ("", ".", "..") or any(
            character in "/\\\x7f" or character < " " for character in name
        ):
            raise FormatError(f"name of entry {index} is not a plain file name: {name!r}")
        return name

    def _check_coverage(self):
        position, gaps = self.metadata_size, 0
        for entry in sorted(
            (entry for entry in self.entries if entry.size), key=lambda entry: entry.offset
        ):
            if entry.offset < position:
                raise FormatError(f"payload of {entry.name!r} overlaps another payload")
            gaps += entry.offset - position
            position = entry.offset + entry.size
        self.unreferenced_bytes = gaps + self.size - position
        if self.unreferenced_bytes:
            self.warnings.append(f"{self.unreferenced_bytes} bytes belong to no entry")

    def chunks(self, entry, buffer):
        """Yield views of ``buffer`` holding the payload of one entry in order."""
        view = memoryview(buffer)
        self._stream.seek(entry.offset)
        remaining = entry.size
        while remaining:
            count = self._stream.readinto(view[:min(remaining, len(view))])
            if not count:
                raise FormatError(f"payload of {entry.name!r} is truncated")
            remaining -= count
            yield view[:count]
