"""Bounded static XTL0 prefix inspection; does not decode or run guest code."""

import io
import json
import struct
import sys
from pathlib import Path

DESCRIPTOR = struct.Struct("<BiiiBI")


XT09_CHUNK = 0x08000000
MAX_DEPTH = 64


def classify(prefix):
    """Name the container of a decoded ``xt*`` stream from its first bytes.

    The FreeArc method name does not identify the container: ``xt`` and
    ``xt2u`` are labels chosen in arc.ini.
    """
    if len(prefix) >= 8 and prefix[:4] == b"XTL0":
        # XTool 0.4/0.5 stores a random GUID where later versions store the depth.
        depth = struct.unpack_from("<i", prefix, 4)[0]
        return "xtl0" if 0 <= depth <= MAX_DEPTH else "xtl0-guid"
    if len(prefix) >= 8 and prefix[:4] in (b"XTL1", b"XTL2"):
        return "xtl-other"  # I/O and executable containers, not precompressed data.
    if len(prefix) >= 8 and prefix[:4] in (b"XTP1", b"XTP2"):
        return "ytool"
    if len(prefix) >= 8 and struct.unpack_from("<I", prefix)[0] == XT09_CHUNK:
        return "xt09"
    return "unknown"


def xt09_record_kinds(prefix):
    """Codec identifiers of the complete records at the start of an xt09 stream."""
    if classify(prefix) != "xt09":
        raise ValueError("expected an XTool 0.9 container")
    count = struct.unpack_from("<i", prefix, 4)[0]
    available = (len(prefix) - 8) // 6
    return {prefix[8 + 6 * index] for index in range(max(0, min(count, available)))}


class Reader:
    def __init__(self, stream, size, budget=1 << 20):
        self.stream, self.size, self.budget = stream, size, budget

    def read(self, size):
        if size < 0 or size > self.size - self.stream.tell():
            raise ValueError("truncated XTL0 prefix")
        if size > self.budget:
            raise ValueError("inspector's 1 MiB read budget exceeded")
        value = self.stream.read(size)
        if len(value) != size:
            raise ValueError("short read in XTL0 prefix")
        self.budget -= size
        return value

    def skip(self, size):
        if size < 0 or size > self.size - self.stream.tell():
            raise ValueError("resource extends beyond input")
        self.stream.seek(size, 1)

    def number(self, fmt):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))[0]

    def short_name(self):
        raw = self.read(self.number("<B"))
        return {
            "raw_hex": raw.hex(),
            "display": raw.decode("ascii", "backslashreplace"),
        }

    def count(self):
        count = self.number("<i")
        if not 0 <= count <= 4096:
            raise ValueError("negative count or inspector's 4096-entry limit exceeded")
        return count

    def resources(self):
        resources = []
        for _ in range(self.count()):
            resource = {"name": self.short_name(), "size": self.number("<i")}
            resource["data_offset"] = self.stream.tell()
            self.skip(resource["size"])
            resources.append(resource)
        return resources


def inspect(stream, size):
    r = Reader(stream, size)
    if r.read(4) != b"XTL0":
        raise ValueError("expected original xtool XTL0 precompression container")
    result = {"magic": "XTL0", "depth": r.number("<i"), "method": r.short_name()}
    result["resources"] = r.resources()
    mode = result["dedup_mode"] = r.number("<i")
    transport = result["transport"] = r.number("<B")
    result["transport_data_offset"] = stream.tell()
    if transport != 0:
        result["stopped"] = "wrapped payload: transport codec not implemented"
        return result
    if mode >= -1:
        result["dedup_entries"] = [
            list(struct.unpack("<ii", r.read(8))) for _ in range(r.count())
        ]
        result["dedup_aux_u64"] = r.number("<Q")
    if mode > 0:
        result["stopped"] = "external SREP payload: not a raw block stream"
        return result
    result["first_resource_update_offset"] = stream.tell()
    result["block_resources"] = r.resources()
    result["first_block_offset"] = stream.tell()
    count = result["stream_count"] = r.number("<i")
    if count < 0:
        result["stopped"] = "negative stream count: terminator"
        return result
    if count > 4096:
        raise ValueError("inspector's 4096-descriptor limit exceeded")
    result["block_data_size"] = r.number("<q")
    if result["block_data_size"] < 0:
        raise ValueError("negative block data size")
    descriptors = []
    for _ in range(count):
        flags, old, new, auxiliary, codec, option = DESCRIPTOR.unpack(r.read(18))
        if old < 0 or new < 0:
            raise ValueError("negative descriptor size")
        descriptors.append(
            dict(
                flags=flags,
                old_size=old,
                new_size=new,
                auxiliary=auxiliary,
                codec_index=codec,
                option=option,
            )
        )
    result["descriptors"] = descriptors
    result["first_block_data_offset"] = stream.tell()
    result["stopped"] = "metadata only; payload, literals and restoration not processed"
    return result


def self_test():
    assert DESCRIPTOR.size == 18
    # Synthetic metadata fixture, deliberately not a claim of codec interoperability.
    header = b"XTL0" + struct.pack("<iB", 2, 4) + b"zstd"
    resource = struct.pack("<iB", 1, 3) + b"dic" + struct.pack("<i", 3) + b"abc"
    framing = struct.pack("<iBi", 0, 0, 1) + struct.pack("<iiQ", 7, 2, 99)
    block_resource = struct.pack("<iB", 1, 1) + b"r" + struct.pack("<i", 2) + b"xy"
    block = struct.pack("<iq", 1, 5) + DESCRIPTOR.pack(1, 9, 5, 3, 2, 0x11223344)
    data = header + resource + framing + block_resource + block
    result = inspect(io.BytesIO(data), len(data))
    assert result["depth"] == 2 and result["method"]["display"] == "zstd"
    assert result["resources"][0]["size"] == 3
    assert result["dedup_entries"] == [[7, 2]]
    assert result["block_resources"][0]["size"] == 2
    assert result["first_block_data_offset"] == len(data)
    assert result["descriptors"][0]["option"] == 0x11223344
    for broken in (data[:-1], b"SREP" + data[4:]):
        try:
            inspect(io.BytesIO(broken), len(broken))
        except ValueError:
            pass
        else:
            raise AssertionError("bad prefix accepted")
    wrapped = header + struct.pack("<iiB", 0, 0, 1)
    assert inspect(io.BytesIO(wrapped), len(wrapped))["transport"] == 1
    empty = header + struct.pack("<iiBiiqi", 0, -2, 0, 0, 0, 0, 80 << 20)
    result = inspect(io.BytesIO(empty), len(empty))
    assert result["first_resource_update_offset"] == 22
    assert result["first_block_offset"] == 26
    assert result["first_block_data_offset"] == 38
    assert result["stream_count"] == result["block_data_size"] == 0
    print(
        "PASS XTL0 synthetic metadata, resource skipping, descriptor layout, truncation, wrapper stop"
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif len(sys.argv) == 2:
        with Path(sys.argv[1]).open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(0)
            print(json.dumps(inspect(stream, size), indent=2))
    else:
        raise SystemExit(
            "usage: python3 -m fitunpack._native.xtool_format FILE | --self-test"
        )
