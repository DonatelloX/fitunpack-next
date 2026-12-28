"""Inspect all unwrapped XTL0 blocks without loading transformed payloads."""

import collections
import json
from pathlib import Path
import sys

from .xtool_format import DESCRIPTOR, Reader, inspect


def blocks(stream, size):
    header = inspect(stream, size)
    if header["transport"] or header["dedup_mode"] != -2:
        raise ValueError("unsupported XTL0 transport/dedup mode")
    stream.seek(header["first_resource_update_offset"])
    yield from block_spans(stream, size)


def block_spans(stream, size):
    """Read blocks from the first resource update, after the stream header."""
    while True:
        reader = Reader(stream, size, budget=2 << 20)
        for _ in range(reader.count()):
            reader.short_name()
            reader.skip(reader.number("<i"))
        count = reader.number("<i")
        if count < 0:
            if stream.tell() != size:
                raise ValueError("unexpected XTL0 trailing data")
            return
        if count > 65536:
            raise ValueError("XTL0 descriptor limit exceeded")
        packed = reader.number("<q")
        if not 0 <= packed <= 1 << 30:
            raise ValueError("invalid XTL0 block size")
        descriptors = [DESCRIPTOR.unpack(reader.read(18)) for _ in range(count)]
        for flags, old, new, _auxiliary, _codec, _option in descriptors:
            if flags & ~7 or min(old, new) < 0 or max(old, new) > 1 << 30:
                raise ValueError("invalid XTL0 descriptor")
        payload = stream.tell()
        if count:
            reader.skip(packed)
        literals = []
        for _ in range(count + 1):
            length = reader.number("<i")
            literals.append((stream.tell(), length))
            reader.skip(length)
        yield descriptors, payload, packed, literals


def main(path):
    path = Path(path)
    histogram = collections.Counter()
    count = 0
    first = []
    with path.open("rb") as stream:
        for descriptors, _, _, _literals in blocks(stream, path.stat().st_size):
            count += 1
            for flags, old, new, aux, codec, option in descriptors:
                histogram[(flags, codec, option)] += 1
                if len(first) < 10:
                    first.append(
                        dict(
                            flags=flags,
                            old=old,
                            new=new,
                            aux=aux,
                            codec=codec,
                            option=option,
                        )
                    )
    print(
        json.dumps(
            dict(
                blocks=count,
                descriptors=first,
                histogram=[
                    dict(flags=k[0], codec=k[1], option=k[2], count=v)
                    for k, v in histogram.items()
                ],
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main(sys.argv[1])
