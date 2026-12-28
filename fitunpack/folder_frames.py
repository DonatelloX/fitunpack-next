"""Reproduce the pinned folder compressor's per-file zstd frames."""

import hashlib
import shutil
import struct
import subprocess

X7_SHA256 = "d3a4851903329ad3a2b22cae79191e44f91449672e96471c35a3b6a82875d865"


def compress_folder(source, destination, helper, *, worker_path, level=8):
    if hashlib.sha256(helper.read_bytes()).hexdigest() != X7_SHA256:
        raise ValueError("unsupported folder compressor build")
    files = sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink())
    output = destination.open("xb")
    try:
        with (
            output,
            subprocess.Popen(
                [
                    str(worker_path),
                    str(level),
                ],
                stdin=subprocess.PIPE,
                stdout=output,
            ) as worker,
        ):
            try:
                for path in files:
                    with path.open("rb") as stream:
                        worker.stdin.write(struct.pack("<Q", path.stat().st_size))
                        shutil.copyfileobj(stream, worker.stdin, 131072)
                worker.stdin.close()
                if worker.wait():
                    raise ValueError("folder compressor failed")
            finally:
                if worker.poll() is None:
                    worker.kill()
    except BaseException:
        destination.unlink()
        raise
