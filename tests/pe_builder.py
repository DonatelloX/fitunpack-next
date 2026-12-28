"""Minimal PE images for tests. They hold no code."""

from struct import pack

RVA = 0x1000


def version_node(key, value=b"", text=False, children=b""):
    body = bytearray(key.encode("utf-16-le") + b"\0\0")
    while (len(body) + 6) % 4:
        body += b"\0"
    body += value
    while (len(body) + 6) % 4:
        body += b"\0"
    body += children
    size = len(value) // 2 if text else len(value)
    return pack("<HHH", len(body) + 6, size, int(text)) + bytes(body)


def version_info(strings, number=(0, 0, 0, 0)):
    entries = b""
    for key, value in strings.items():
        node = version_node(key, (value + "\0").encode("utf-16-le"), text=True)
        entries += node + b"\0" * (-len(node) % 4)
    fixed = pack("<13I", 0xFEEF04BD, 0x10000, number[0] << 16 | number[1], number[2] << 16 | number[3], *[0] * 9)
    table = version_node("StringFileInfo", children=version_node("040904b0", children=entries))
    return version_node("VS_VERSION_INFO", fixed, children=table)


def build(*, machine=0x8664, dll=False, imports=(), strings=None, number=(0, 0, 0, 0), signed=False):
    wide = machine != 0x14C
    body, directories = bytearray(), [(0, 0)] * 16
    if imports:
        table = 20 * (len(imports) + 1)
        names, rows = b"", b""
        for name in imports:
            rows += pack("<5I", 0, 0, 0, RVA + table + len(names), 0)
            names += name.encode() + b"\0"
        directories[1] = RVA, table
        body += rows + bytes(20) + names
        body += b"\0" * (-len(body) % 16)
    if strings is not None:
        start, data = len(body), version_info(strings, number)
        # Three directory levels, one entry each, then the data entry.
        for level, identifier in enumerate((16, 1, 0x409)):
            target = 24 * (level + 1) | (0x80000000 if level < 2 else 0)
            body += pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + pack("<II", identifier, target)
        body += pack("<4I", RVA + start + 88, len(data), 0, 0) + data
        directories[2] = RVA + start, 88 + len(data)
    optional = pack("<H", 0x20B if wide else 0x10B) + bytes(58) + pack("<I", 0x400)
    optional += bytes((108 if wide else 92) - len(optional)) + pack("<I", 16)
    header_size = 0x400
    raw = bytes(body)
    if signed:
        directories[4] = header_size + len(raw), 16
    optional += b"".join(pack("<II", *item) for item in directories)
    image = b"MZ" + bytes(58) + pack("<I", 64) + b"PE\0\0"
    image += pack("<HHIIIHH", machine, 1, 0, 0, 0, len(optional), 0x2002 if dll else 2) + optional
    image += pack("<8sIIII", b".rsrc", len(raw), RVA, len(raw), header_size) + bytes(16)
    return image.ljust(header_size, b"\0") + raw + (bytes(16) if signed else b"")
