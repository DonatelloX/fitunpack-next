"""Deterministic synthetic inputs. Nothing here comes from third-party content."""

import hashlib
import json
import struct


def noise(size, seed):
    """Bytes of a hash counter: stable across Python versions, unlike ``random``."""
    blocks = (hashlib.sha256(f"{seed}:{index}".encode()).digest() for index in range(size // 32 + 1))
    return b"".join(blocks)[:size]


def words(count, seed):
    table = [noise(3 + index % 7, f"word{index}").hex()[:3 + index % 7] for index in range(300)]
    picks = noise(2 * count, seed)
    return [
        table[(picks[2 * index] * picks[2 * index + 1]) % len(table)] for index in range(count)
    ]


def text(count, seed):
    tokens = words(count, seed)
    return "\n".join(" ".join(tokens[i:i + 11]) for i in range(0, count, 11)).encode()


def pixels():
    """RGB rows, each with a PNG filter byte. Mostly smooth, with some noise."""
    width, height = 96, 64
    grain = noise(width * height, "grain")
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row += bytes(((x * 2 + y) & 255, (y * 3) & 255, 128 + (grain[y * width + x] >> 5)))
        rows.append(bytes(row))
    return b"".join(rows)


def build():
    names = words(900, "names")
    values = struct.unpack("<900I", noise(3600, "values"))
    rows = list(zip(range(900), names, values))
    return {
        "empty": b"",
        "random": noise(20_000, "random"),
        "repetitive": b"abcabcabd" * 5_000 + bytes(30_000),
        "text": text(5_000, "text"),
        "json": json.dumps(
            [{"id": i, "name": n, "value": v % 10_000, "on": v % 2 == 0} for i, n, v in rows],
            separators=(", ", ": "),
        ).encode(),
        "xml": b"<items>\n" + b"".join(
            f'  <item id="{i}"><name>{n}</name><value>{v % 997}</value></item>\n'.encode()
            for i, n, v in rows
        ) + b"</items>\n",
        "pixels": pixels(),
        "long": b"".join(text(9_000, f"long{i}") + noise(3_000, f"gap{i}") for i in range(4)),
    }
