"""Bounded decoder for the FreeArc delta table-filter stream.

Format/transform: Bulat Ziganshin's Delta.cpp (2008), delta_decompress,
unreorder_table and undiff_table. This is not a generic byte-delta filter.
"""

import struct


def undelta(data: bytes) -> bytes:
    result = bytearray()
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError("truncated delta block header")
        size, table_size = struct.unpack_from("<II", data, offset)
        offset += 8
        if not 0 < size <= 8 * 1024 * 1024 or table_size % 4:
            raise ValueError("invalid delta block size")
        end = offset + 3 * table_size + size
        if end > len(data):
            raise ValueError("truncated delta table/block")
        count = table_size // 4
        skips = struct.unpack_from(f"<{count}I", data, offset)
        types = struct.unpack_from(f"<{count}I", data, offset + table_size)
        rows = struct.unpack_from(f"<{count}I", data, offset + 2 * table_size)
        block = bytearray(data[offset + 3 * table_size : end])
        position = 0
        for skip, kind, length in zip(skips, types, rows):
            width = kind.bit_length() - 1
            position += skip
            stop = position + width * length
            if not 1 <= width <= 30 or not length or stop > size:
                raise ValueError("invalid delta table range/type")
            immutable = [bool(kind & (1 << column)) for column in range(width)]
            fixed_count = sum(immutable)
            if 0 < fixed_count < width:
                encoded = block[position:stop]
                fixed, mutable = 0, fixed_count * length
                for index in range(width * length):
                    if immutable[index % width]:
                        block[position + index] = encoded[fixed]
                        fixed += 1
                    else:
                        block[position + index] = encoded[mutable]
                        mutable += 1
            for row in range(1, length):
                carry = 0
                for column in range(width):
                    if immutable[column]:
                        carry = 0
                        continue
                    index = position + row * width + column
                    value = block[index] + block[index - width] + carry
                    block[index], carry = value & 255, value >> 8
            position = stop
        result.extend(block)
        offset = end
    return bytes(result)


def undelta_file(source, destination, *, progress=None):
    """Decode bounded blocks without buffering a whole solid archive."""
    with source.open("rb") as stream, destination.open("xb") as output:
        while header := stream.read(8):
            if len(header) != 8:
                raise ValueError("truncated delta header")
            size, table_size = struct.unpack("<II", header)
            if (
                not 0 < size <= 8 * 1024 * 1024
                or table_size > 8 * 1024 * 1024
                or table_size % 4
            ):
                raise ValueError("invalid delta block size")
            rest = stream.read(table_size * 3 + size)
            output.write(undelta(header + rest))
            if progress:
                progress(stream.tell(), output.tell())
