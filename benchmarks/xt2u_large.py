"""Decode one large synthetic XTL0 stream with farc and report time and memory.

Usage: python3 benchmarks/xt2u_large.py FARC WORKDIR [--mib 40] [--legacy]
The container is written by the test generator; its zlib streams come from Python's zlib.
"""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import test_xtool_fixtures as xtool
from tests import test_farc
from fitunpack.arc import inspect_archive, verify_file
from fitunpack.native import extract_farc_archive, native_checksum



def measure(farc, archive):
    info = inspect_archive(archive, file_records=True)
    verified = archive.with_name("verified")
    start = time.monotonic()
    extract_farc_archive(farc, archive, verified, info, lambda message: None)
    elapsed = time.monotonic() - start
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    output, crc = verified / "fixture.out", 0
    exact = verify_file(output, info.blocks[0].files[0], info.polynomial, crc_update=native_checksum())
    with output.open("rb") as stream:
        while data := stream.read(4 << 20):
            crc = zlib.crc32(data, crc)
    print(json.dumps({
        "identical": exact, "crc32": crc, "wall_s": round(elapsed, 1),
        "cpu_s": round(usage.ru_utime + usage.ru_stime, 1), "peak_rss_mib": usage.ru_maxrss >> 10,
    }))


parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("farc")
parser.add_argument("workdir", type=Path)
parser.add_argument("--mib", type=int, default=40, help="output size; the container is about six times larger")
parser.add_argument("--measure", action="store_true", help=argparse.SUPPRESS)
parser.add_argument("--legacy", action="store_true")
options = parser.parse_args()

if options.measure:
    measure(options.farc, options.workdir)
    sys.exit()
plain = xtool.sample(8 << 20, 7)
streams = [(b"gap", plain, level, 8) for level in (1, 6, 9)]
one = sum(len(xtool.raw_deflate(plain, level, 8)) + 3 for level in (1, 6, 9)) + 4
chunks = [(streams, b"tail")] * max(1, (options.mib << 20) // one)
# Equal chunks are encoded once; the generator would otherwise deflate each of them.
encode = lru_cache(maxsize=None)(xtool.raw_deflate)
xtool.raw_deflate = encode
# The checksum in pure Python would take far longer than the decoder.
test_farc.checksum = lambda data, polynomial: native_checksum()(data, polynomial, 0)
payload, expected = xtool.xtl0(chunks, legacy=options.legacy, codec=5 if options.legacy else 6)
with tempfile.TemporaryDirectory(dir=options.workdir) as folder:
    archive = Path(folder, "large.bin")
    archive.write_bytes(test_farc.storing_control_archive(payload, expected, b"xt2u"))
    sizes = {"container_mib": len(payload) >> 20, "output_mib": len(expected) >> 20,
             "crc32": zlib.crc32(expected)}
    del payload, expected
    # A child inherits the peak memory of its parent, so a fresh process measures farc.
    report = subprocess.run(
        [sys.executable, __file__, options.farc, archive, "--measure"],
        stdout=subprocess.PIPE, text=True, check=True,
    ).stdout.splitlines()[-1]
    report = json.loads(report)
    report["identical"] = report["identical"] and report.pop("crc32") == sizes.pop("crc32")
    print(json.dumps({**sizes, **report}))
