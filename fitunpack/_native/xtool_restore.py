"""Restore verified, unwrapped XTL0/zstd layers using version-pinned workers."""

import hashlib
from pathlib import Path
import struct
import subprocess
import sys

from .xtool_scan import blocks

DLL_HASHES = {
    "9f99871d03dba3b57b7837ec0943b8daab25cd4ce90848866476a9e2714d3a1c",
    "7b4d50b3fa84b046ea8a132c88307f0dd62befa4a73b4ef460249899ac3645f0",
    "9bef1e2c8eee89d9f54713f01808aacb195bbded5991e11f80b88d132b60f5e4",
    "f0f830ac40086d63d6133056054471dc757ca0841ad64a59e1c32a3c0c95104d",
}


def copy_range(stream, output, offset, length):
    stream.seek(offset)
    while length:
        data = stream.read(min(length, 4 << 20))
        if not data:
            raise ValueError("truncated XTL0 literal")
        output.write(data)
        length -= len(data)


def restore(source: Path, destination: Path, dll: Path, worker_path=None, progress=None):
    if hashlib.sha256(dll.read_bytes()).hexdigest() not in DLL_HASHES:
        raise ValueError("unverified zstd helper version")
    if worker_path is None:
        from ..workers import worker

        worker_path = worker("zstd_bridge")
    worker = subprocess.Popen(
        [str(worker_path), str(dll)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    created = False
    try:
        with source.open("rb") as stream, destination.open("xb") as output:
            created = True
            for number, (descriptors, payload, packed, literals) in enumerate(
                blocks(stream, source.stat().st_size), 1
            ):
                end = stream.tell()
                consumed = 0
                for descriptor, literal in zip(descriptors, literals):
                    flags, old, new, auxiliary, codec, option = descriptor
                    if (
                        flags not in (0, 1)
                        or codec != 10
                        or bool(flags) != bool(option >> 31)
                    ):
                        raise ValueError(
                            f"unsupported XTL0 flags/codec: {flags}/{codec}"
                        )
                    if new > 128 << 20 or not 0 < old <= new or consumed + new > packed:
                        raise ValueError("invalid XTL0 zstd stream size")
                    copy_range(stream, output, *literal)
                    stream.seek(payload + consumed)
                    data = stream.read(new)
                    if len(data) != new:
                        raise ValueError("truncated XTL0 transformed stream")
                    patch = b""
                    if flags:
                        if len(data) < 5:
                            raise ValueError("missing XTL0 correction frame")
                        length = struct.unpack_from("<I", data, len(data) - 4)[0]
                        if not 0 < length < len(data) - 4:
                            raise ValueError("invalid XTL0 correction length")
                        data, patch = data[: -length - 4], data[-length - 4 : -4]
                    worker.stdin.write(struct.pack("<III", old, len(data), option))
                    worker.stdin.write(data)
                    if patch:
                        worker.stdin.write(struct.pack("<I", len(patch)))
                        worker.stdin.write(patch)
                    worker.stdin.flush()
                    encoded = worker.stdout.read(old)
                    if len(encoded) != old:
                        raise ValueError("zstd worker failed or returned a short frame")
                    output.write(encoded)
                    consumed += new
                if consumed != packed:
                    raise ValueError("XTL0 transformed payload length mismatch")
                copy_range(stream, output, *literals[-1])
                stream.seek(end)
                if progress:
                    progress(end, output.tell())
                elif number % 100 == 0:
                    print(
                        f"{source.name}: {number} blocks, {output.tell()} restored bytes",
                        flush=True,
                    )
        worker.stdin.close()
        if worker.wait() != 0:
            raise ValueError("zstd worker failed")
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise
    finally:
        if worker.poll() is None:
            worker.terminate()
        worker.wait()
        worker.stdout.close()


if __name__ == "__main__":
    restore(*(Path(arg) for arg in sys.argv[1:]))
