"""Lossless recompression profiles, independent from FreeArc codecs."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .process import run_active
from .workers import worker


@dataclass(frozen=True)
class Recompressor:
    input_format: str
    output_format: str
    worker_name: str
    version: str
    max_input: int
    validation: str
    status: str
    arguments: tuple = ()


RECOMPRESSORS = {
    "yaz0-level1": Recompressor(
        "opaque bytes (including serialized SARC)", "Yaz0",
        "yaz0_level1", "256-byte window, greedy, oldest-match ties",
        160 << 20, "deterministic synthetic bytes and Odyssey installer MD5",
        "SUPPORTED_WITH_PROFILE",
    ),
    "yaz0-level9": Recompressor(
        "opaque bytes", "Yaz0", "yaz0_level1", "4096-byte window, greedy, oldest-match ties",
        160 << 20, "Wiimms SZS Tools 2.23a reference samples and Mario Kart 8 Deluxe installer MD5",
        "SUPPORTED_WITH_PROFILE", ("9",),
    ),
}


def recompress(method, source, target, *, log=print):
    if method not in RECOMPRESSORS:
        raise ArchiveError(f"unknown recompression profile: {method}")
    profile = RECOMPRESSORS[method]
    input_size = source.stat().st_size
    if input_size > profile.max_input:
        raise ArchiveError(f"{source.name}: recompression input exceeds {profile.max_input} bytes")
    executable = worker(profile.worker_name, log)
    with TemporaryDirectory(prefix="yaz0-", dir=target.parent) as directory:
        staged = Path(directory) / "encoded.szs"
        try:
            run_active([executable, source, staged, *profile.arguments], timeout=600)
            with staged.open("rb") as stream:
                header = stream.read(16)
            if (
                len(header) != 16 or header[:4] != b"Yaz0"
                or int.from_bytes(header[4:8], "big") != input_size
                or staged.stat().st_size > 16 + input_size + (input_size + 7) // 8
            ):
                raise ArchiveError("recompression worker produced an invalid Yaz0 envelope")
            os.link(staged, target)
        except (OSError, subprocess.SubprocessError, ArchiveError) as error:
            raise ArchiveError(f"{source.name}: Yaz0 recompression failed: {error}") from error
