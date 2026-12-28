"""Run the fixed-image Razor bridge against fg-03, without running EXE startup."""

import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

from fitunpack.arc import inspect_archive
from fitunpack.workers import worker


def main():
    if len(sys.argv) != 4:
        raise SystemExit("usage: razor_probe.py RAZOR_IMAGE FG03 OUTPUT")
    image, archive, output = map(Path, sys.argv[1:])
    expected = "a84ccbd5083f45bf2d085ad0942619033376d4c5ed17a9263a4f34826a14c550"
    if hashlib.sha256(image.read_bytes()).hexdigest() != expected:
        raise SystemExit("unsupported Razor image: SHA-256 mismatch")
    info = inspect_archive(archive)
    blocks = [block for block in info.blocks if block.packed_size]
    if len(blocks) != 1 or blocks[0].method != "srep:m3yf+dispack070+delta+rzs":
        raise SystemExit("unsupported archive payload chain")
    block = blocks[0]
    if block.packed_size > 128 * 1024 * 1024:
        raise SystemExit("Razor input exceeds the bootstrap limit")
    with archive.open("rb") as stream:
        stream.seek(block.offset)
        data = stream.read(block.packed_size)
    if len(data) != block.packed_size or data[16:20] != b"CM(\x05":
        raise SystemExit("unexpected Razor framing")
    decoded_size = int.from_bytes(data[:8], "little")
    packed_size = int.from_bytes(data[8:16], "little")
    # A read transcript may be longer than the seekable file it represents.
    if (
        not 0 < packed_size <= 128 * 1024 * 1024
        or not 0 < decoded_size <= 512 * 1024 * 1024
    ):
        raise SystemExit("Razor frame length mismatch")
    print(
        f"Razor frame: {packed_size} packed, {decoded_size} decoded bytes", flush=True
    )
    with tempfile.TemporaryDirectory(prefix="fitunpack-razor-") as work:
        raw = Path(work) / "payload.rz"
        raw.write_bytes(data[16:])
        return subprocess.run(
            [
                str(worker("razor")),
                str(image.resolve()),
                str(raw),
                str(packed_size),
                str(output.resolve()),
            ]
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
