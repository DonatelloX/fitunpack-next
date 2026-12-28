"""Time and peak memory of the FreeArc codecs: fitunpack-freearc and farc.

Usage: python3 -m benchmarks.freearc_bench ENCODER WORKER FARC SCRATCH [MIB]

ENCODER is the 32-bit reference build. The input is synthetic. Each row is the
best of three runs and includes writing the output. farc also checks the CRC.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

from tests.codec_fixtures.sources import text
from tests.test_farc import storing_control_archive

METHODS = (
    "lzma:8mb:max", "ppmd:8:48mb", "grzip", "tor:5", "lzp", "dict", "rep:8mb", "mm:2*16", "exe",
    "4x4:b4mb:lzma:4mb", "4x4:b4mb:grzip",
)


def measure(command, output):
    """Return the best time and the largest resident size, children included."""
    best, memory = None, 0
    for _ in range(3):
        shutil.rmtree(output, ignore_errors=True) if output.is_dir() else output.unlink(missing_ok=True)
        started = monotonic()
        result = subprocess.run(
            ["/usr/bin/time", "-f", "%M", *map(str, command)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        elapsed = monotonic() - started
        if result.returncode:
            return None
        best = min(best or elapsed, elapsed)
        memory = max(memory, int(result.stderr.split()[-1]))
    return best, memory / 1024


def main():
    encoder, worker, farc, scratch = map(Path, sys.argv[1:5])
    size = int(sys.argv[5] if len(sys.argv) > 5 else 32) << 20
    part = b"".join(text(40_000, f"bench{index}") + os.urandom(20_000) for index in range(40))
    data = (part * (size // len(part) + 1))[:size]
    scratch.mkdir(parents=True, exist_ok=True)
    plain, packed, output, archive, tree = (scratch / name for name in ("plain", "packed", "out", "a.arc", "tree"))
    plain.write_bytes(data)
    print(f"{size >> 20} MiB\n{'Method':<20} {'Ratio':>6} {'worker MiB/s':>13} {'RAM MiB':>8} {'farc MiB/s':>11} {'RAM MiB':>8}")
    for method in METHODS:
        packed.unlink(missing_ok=True)
        subprocess.run([encoder, "encode", method, plain, packed], check=True, stdout=subprocess.DEVNULL)
        archive.write_bytes(storing_control_archive(packed.read_bytes(), data, method.encode()))
        row = f"{method:<20} {packed.stat().st_size / size:>6.2f}"
        for command, target, width in (
            ([worker, "decode", method, packed, output, "--max-size", size], output, 13),
            ([farc, "--crc-poly", "0x0895171b", "extract", "--verify-crc", "--output", tree, archive], tree, 11),
        ):
            found = measure(command, target)
            if found:
                decoded = target if target.is_file() else target / "fixture.out"
                assert decoded.read_bytes() == data, method
                row += f" {size / (1 << 20) / found[0]:>{width}.0f} {found[1]:>8.0f}"
            else:
                row += f" {'-':>{width}} {'-':>8}"
        print(row, flush=True)


if __name__ == "__main__":
    main()
