"""Rebuild the stored FreeArc streams.

Usage: python3 -m tests.freearc_fixtures.generate ENCODER

ENCODER is a 32-bit build of the FreeArc sources with GRZip left unmodified, so
it is independent from the 64-bit worker under test and from farc. The steps
are in docs/installer-components.md.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
from struct import pack
import subprocess
import tempfile

from tests.codec_fixtures import sources as shared

from . import DATA, ROOT

METHODS = (
    ("lzma", "text"), ("lzma:1mb:max:bt4:lc8", "json"), ("lzma:64kb:fast:ht4:lp2:pb0:lc2", "records"),
    ("ppmd", "text"), ("ppmd:16:192mb", "json"), ("ppmd:4:1mb:r", "xml"), ("ppmd:8:8mb:c16kb", "text"),
    ("grzip", "text"), ("grzip:m1", "json"), ("grzip:m2", "xml"), ("grzip:m3", "records"),
    ("grzip:m4", "code"), ("grzip:64kb:l32:h15", "text"),
    ("lzp", "repeats"), ("lzp:1mb:92%:145:h18:d1mb", "repeats"),
    ("dict", "prose"), ("dict:p", "prose"), ("dict:4mb:80%:l100", "xml"),
    ("tor:1", "text"), ("tor:2", "json"), ("tor:3", "xml"), ("tor:5", "records"), ("tor:7", "code"),
    ("tor:11", "text"),
    ("rep", "repeats"), ("rep:1mb", "repeats"), ("mm:2*16", "audio"), ("mm:1*8", "records"), ("mm", "audio"),
    ("exe", "code"),
    ("4x4:lzma", "text"), ("4x4:b32kb:tor:3", "json"), ("4x4:b16kb:ppmd:6:4mb", "xml"),
    ("4x4:t2:b32kb:grzip", "text"), ("grzip", "random"), ("lzma", "random"),
)


PROSE = (
    "the and that with from this have which their would there other about these could after first "
    "people water because through number little before should where between under never while might"
).split()


def is_stored(plain, stream):
    """Whether the codec only copied its input, which would prove nothing."""
    chunks = range(0, len(plain) - 256, 256)
    return len(stream) >= len(plain) and sum(plain[i:i + 256] in stream for i in chunks) > len(chunks) / 2


def sources():
    """Synthetic inputs that make each filter or model do actual work."""
    result = shared.build()
    rng = random.Random(20261216)
    block = rng.randbytes(9000)
    result["repeats"] = b"".join(block + rng.randbytes(700) for _ in range(5))
    result["records"] = b"".join(pack("<IHBB", i * 12, 900 + i % 37, i % 5, 0) for i in range(4000))
    result["audio"] = b"".join(
        pack("<hh", int(9000 * math.sin(i / 30)) + rng.randrange(40), int(7000 * math.cos(i / 47)))
        for i in range(9000)
    )
    # x86 near calls to a few targets: the pattern that BCJ rewrites.
    code = bytearray()
    while len(code) < 40000:
        code += b"\x55\x8b\xec\x8b\x45\x08\x50"
        target = rng.choice((0x1000, 0x2400, 0x7310, 0x9000))
        code += b"\xe8" + pack("<i", target - len(code) - 5) + b"\x5d\xc3"
    result["code"] = bytes(code)
    result["prose"] = "".join(
        PROSE[a * b % len(PROSE)] + (", " if c < 20 else ".\n" if c < 35 else " ")
        for a, b, c in zip(*[iter(rng.randbytes(24000))] * 3)
    ).encode()
    result["random"] = result["random"][:8192]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("encoder", type=Path)
    encoder = parser.parse_args().encoder
    revision = json.loads(subprocess.check_output([encoder, "capabilities"]))["revision"]
    inputs, fixtures = sources(), []
    DATA.mkdir(exist_ok=True)
    for old in DATA.glob("*.bin"):
        old.unlink()
    with tempfile.TemporaryDirectory() as scratch:
        plain, packed = Path(scratch, "plain"), Path(scratch, "packed")
        for number, (method, source) in enumerate(METHODS, 1):
            data = inputs[source]
            plain.write_bytes(data)
            packed.unlink(missing_ok=True)
            subprocess.run([encoder, "encode", method, plain, packed], check=True, stdout=subprocess.DEVNULL)
            stream = packed.read_bytes()
            if is_stored(data, stream) and source != "random":
                raise SystemExit(f"{method} does nothing on {source}")
            file = f"{number:02}-{method.split(':')[0]}-{source}.bin"
            (DATA / file).write_bytes(stream)
            fixtures.append({
                "file": file, "method": method, "source": source, "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "encoded_sha256": hashlib.sha256(stream).hexdigest(),
            })
    (ROOT / "manifest.json").write_text(json.dumps({
        "encoder": f"mirror/freearc {revision}, 32-bit build", "license": "CC0-1.0", "fixtures": fixtures,
    }, indent=1) + "\n")


if __name__ == "__main__":
    main()
