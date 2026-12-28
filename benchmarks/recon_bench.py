"""Time and peak memory of the DEFLATE reconstruction backends on synthetic data.

Usage: python3 benchmarks/recon_bench.py RECON [--mib N] [--preflate BIN] [--precomp BIN]
The two reference encoders are only needed for the preflate and precomp rows.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.codec_fixtures.sources import noise, text


def measure(command):
    result = subprocess.run(["/usr/bin/time", "-v", *map(str, command)], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr)
    clock = re.search(r"Elapsed.*: ([\d:.]+)\n", result.stderr).group(1)
    seconds = sum(float(part) * 60 ** index for index, part in enumerate(reversed(clock.split(":"))))
    peak = int(re.search(r"Maximum resident set size \(kbytes\): (\d+)", result.stderr).group(1))
    return seconds, peak * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("recon", type=Path)
    parser.add_argument("--mib", type=int, default=16)
    parser.add_argument("--preflate")
    parser.add_argument("--precomp")
    options = parser.parse_args()
    size = options.mib << 20
    unit = text(60_000, "bench") + noise(100_000, "bench")
    # A changing prefix keeps distant repetitions from being identical.
    plain = b"".join(f"{i:08}".encode() + unit for i in range(size // len(unit) + 1))[:size]
    rows = []

    def row(backend, operation, command):
        seconds, peak = measure(command)
        rows.append({
            "backend": backend, "operation": operation, "plain_mib": options.mib,
            "seconds": round(seconds, 2), "mib_per_second": round(options.mib / max(seconds, 0.01), 1),
            "peak_bytes": peak,
        })
        print(rows[-1], file=sys.stderr)

    with tempfile.TemporaryDirectory(prefix="recon-bench-") as directory:
        work = Path(directory)
        stream = zlib.compressobj(6, zlib.DEFLATED, -15)
        raw = stream.compress(plain) + stream.flush()
        (work / "raw").write_bytes(raw)
        check = ["--size", len(raw), "--sha256", hashlib.sha256(raw).hexdigest()]
        for backend in ("zlib", "preflate-rs"):
            files = work / f"{backend}.plain", work / f"{backend}.meta"
            row(backend, "split and verify", [options.recon, "split", backend, work / "raw", *files])
            row(backend, "restore", [options.recon, "restore", backend, *files, work / f"{backend}.out", *check])
        if options.preflate:
            subprocess.run([options.preflate, "-s", work / "raw"], check=True, stdout=subprocess.DEVNULL)
            row("preflate", "restore", [
                options.recon, "restore", "preflate", work / "raw.u", work / "raw.r", work / "p.out", *check])
        if options.precomp:
            packed = b"\x1f\x8b\x08\0\0\0\0\0\0\xff" + raw + zlib.crc32(plain).to_bytes(4, "little") + (
                len(plain).to_bytes(4, "little"))
            (work / "a.gz").write_bytes(packed)
            subprocess.run([options.precomp, "-cn", "-e", f"-o{work / 'a.pcf'}", work / "a.gz"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            row("precomp", "restore", [
                options.recon, "restore-container", "precomp", work / "a.pcf", work / "c.out",
                "--size", len(packed), "--sha256", hashlib.sha256(packed).hexdigest()])
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
