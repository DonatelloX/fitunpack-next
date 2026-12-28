"""Read-only description of Windows executables. Nothing is loaded or run."""

from dataclasses import asdict, dataclass, field
import struct

MACHINES = {
    0x014C: "x86", 0x8664: "x86-64", 0xAA64: "ARM64", 0x01C0: "ARM", 0x01C4: "ARMv7", 0x0200: "IA-64",
}
DLL = 0x2000
MAX_IMPORTS = 4096
MAX_RESOURCES = 4096


class PEError(ValueError):
    """The data is not a readable PE image."""


@dataclass
class Image:
    format: str  # PE32 or PE32+
    architecture: str
    is_dll: bool
    file_version: str = ""
    strings: dict = field(default_factory=dict)  # ProductName, FileDescription, LegalCopyright...
    imports: list = field(default_factory=list)
    signature: str = "ABSENT"  # or PRESENT_NOT_VERIFIED
    sections: list = field(default_factory=list)

    def as_dict(self):
        return asdict(self)


def is_mz(data):
    return data[:2] == b"MZ"


class _Reader:
    def __init__(self, data):
        self.data, self.sections, self.headers = data, [], 0

    def unpack(self, layout, offset):
        if offset < 0:
            raise PEError("negative offset")
        try:
            return struct.unpack_from("<" + layout, self.data, offset)
        except struct.error as error:
            raise PEError("truncated image") from error

    def offset(self, rva):
        for start, size, raw, raw_size in self.sections:
            if start <= rva < start + max(size, raw_size):
                if rva - start >= raw_size:
                    break
                return raw + rva - start
        if rva < self.headers:
            return rva
        raise PEError("address outside the file")

    def name(self, rva):
        start = self.offset(rva)
        end = self.data.find(b"\0", start, start + 512)
        if end < 0:
            raise PEError("unterminated name")
        return self.data[start:end].decode("ascii", "replace")


def _imports(reader, rva):
    found, position = [], reader.offset(rva)
    for index in range(MAX_IMPORTS):
        entry = reader.unpack("5I", position + 20 * index)
        if not entry[3]:
            break
        found.append(reader.name(entry[3]))
    return sorted(set(found), key=str.lower)


def _version_resource(reader, rva):
    """Return the bytes of the first RT_VERSION resource, or None."""
    root, budget = reader.offset(rva), MAX_RESOURCES
    position, wanted = root, 16
    for _ in range(3):  # Type, name, language.
        named, numbered = reader.unpack("HH", position + 12)
        chosen = None
        for index in range(named + numbered):
            budget -= 1
            if budget < 0:
                raise PEError("too many resources")
            identifier, target = reader.unpack("II", position + 16 + 8 * index)
            if wanted is None or identifier == wanted:
                chosen = target
                break
        if chosen is None:
            return None
        wanted = None
        position = root + (chosen & 0x7FFFFFFF)
        if not chosen & 0x80000000:
            address, size = reader.unpack("II", position)
            start = reader.offset(address)
            return reader.data[start:start + min(size, 1 << 16)]
    return None


def _version_block(data, position, limit):
    """Yield (key, value bytes, start of children, end) of one version node."""
    if position + 6 > limit:
        return None
    length, value_length, kind = struct.unpack_from("<HHH", data, position)
    end = position + length
    if length < 6 or end > limit:
        return None
    key_end = position + 6
    while key_end + 2 <= end and data[key_end:key_end + 2] != b"\0\0":
        key_end += 2
    key = data[position + 6:key_end].decode("utf-16-le", "replace")
    value = (key_end + 2 + 3) & ~3
    size = value_length * 2 if kind == 1 else value_length
    return key, data[value:min(value + size, end)], (min(value + size, end) + 3) & ~3, end


def _version(data):
    """Return the fixed file version and the first string table."""
    root = _version_block(data, 0, len(data))
    if not root or root[0] != "VS_VERSION_INFO":
        return "", {}
    _, fixed, position, end = root
    version = ""
    if len(fixed) >= 16 and fixed[:4] == b"\xbd\x04\xef\xfe":
        high, low = struct.unpack_from("<II", fixed, 8)
        version = f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"
    strings = {}
    while block := _version_block(data, position, end):
        if block[0] == "StringFileInfo":
            table = _version_block(data, block[2], block[3])
            entry = table and _version_block(data, table[2], table[3])
            while entry:
                strings[entry[0]] = entry[1].decode("utf-16-le", "replace").split("\0")[0].strip()
                entry = _version_block(data, (entry[3] + 3) & ~3, table[3])
        position = (block[3] + 3) & ~3
    return version, strings


def parse(data):
    """Describe a PE image held in memory. Damaged optional tables are skipped."""
    reader = _Reader(data)
    if not is_mz(data):
        raise PEError("no MZ signature")
    (start,) = reader.unpack("I", 0x3C)
    if data[start:start + 4] != b"PE\0\0":
        raise PEError("MZ program without a PE header")
    machine, count, _, _, _, optional, flags = reader.unpack("HHIIIHH", start + 4)
    header = start + 24
    (magic,) = reader.unpack("H", header)
    if magic not in (0x10B, 0x20B):
        raise PEError(f"unknown optional header {magic:#x}")
    directories = header + (96 if magic == 0x10B else 112)
    (reader.headers,) = reader.unpack("I", header + 60)
    (number,) = reader.unpack("I", directories - 4)
    table = [
        reader.unpack("II", directories + 8 * index) for index in range(min(number, 16))
        if directories + 8 * index + 8 <= header + optional
    ]
    names = []
    for index in range(count):
        position = header + optional + 40 * index
        name, size, address, raw_size, raw = reader.unpack("8s4I", position)
        names.append(name.rstrip(b"\0").decode("ascii", "replace"))
        reader.sections.append((address, size, raw, raw_size))
    image = Image(
        "PE32" if magic == 0x10B else "PE32+", MACHINES.get(machine, f"unknown ({machine:#06x})"),
        bool(flags & DLL), sections=names,
    )
    if len(table) > 1 and table[1][0]:
        try:
            image.imports = _imports(reader, table[1][0])
        except PEError:
            pass
    if len(table) > 2 and table[2][0]:
        try:
            resource = _version_resource(reader, table[2][0])
            if resource:
                image.file_version, image.strings = _version(resource)
        except PEError:
            pass
    if len(table) > 4 and table[4][0] and table[4][1]:
        # A file offset, not an address. The certificate chain is not evaluated.
        if table[4][0] + table[4][1] <= len(data):
            image.signature = "PRESENT_NOT_VERIFIED"
    return image
