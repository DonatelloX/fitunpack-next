"""Opt-in local stream decoders for the CRC-checked native pipeline."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .backends import StageBackend
from .process import run_active
from .status import Status
from . import wine_sandbox


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _decoder(method, source, digest, arguments, runtime, wine, bwrap):
    def decode(archive, offset, length, target):
        from .native import copy_span

        try:
            with TemporaryDirectory(prefix="stage-decoder-", dir=target.parent) as directory:
                root = Path(directory)
                program = root / source.name
                shutil.copyfile(source, program)
                if _digest(program) != digest:
                    raise ArchiveError(f"{method}: decoder SHA-256 mismatch ({source.name})")
                program.chmod(0o700)
                with program.open("rb") as stream:
                    windows = stream.read(2) == b"MZ"
                if windows != (runtime == "wine"):
                    raise ArchiveError(f"{method}: executable does not match configured runtime {runtime}")
                command = [str(program), *arguments]
                if runtime == "wine":
                    command = wine_sandbox.command(bwrap, wine, program, arguments)
                if offset or archive.stat().st_size != length:
                    input_path = root / "input.bin"
                    copy_span(archive, input_path, offset, length)
                else:
                    input_path = archive
                with input_path.open("rb") as stdin, target.open("xb") as stdout, (
                    target.parent / "decoder.log"
                ).open("wb") as stderr:
                    run_active(
                        command, cwd=root,
                        stdin=stdin, stdout=stdout, stderr=stderr,
                    )
        except (OSError, subprocess.SubprocessError) as error:
            raise ArchiveError(f"{method}: stage decoder failed ({error}); see {target.parent / 'decoder.log'}") from error

    return decode


def load(path):
    """Read an operator-owned manifest. Installer commands supply identification only."""
    from .backends import validate
    from .extract import find_tool

    folder = path.resolve().parent
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("decoders"), dict) or not data["decoders"]:
        raise ValueError("Stage decoder manifest requires a non-empty decoders object")
    wine_path = find_tool("FITUNPACK_WINE", ["wine"])
    wine_path = Path(shutil.which(wine_path) or wine_path).absolute() if wine_path else None
    wine = wine_path.resolve() if wine_path else None
    bwrap = shutil.which("bwrap")

    def missing_wine():
        if not wine:
            return "missing dependency (wine or FITUNPACK_WINE)"
        if not bwrap:
            return "missing dependency (bwrap is required to isolate Wine)"
        try:
            wine_sandbox.runtime_root(wine)
        except ValueError as error:
            return str(error)
        return None

    result = {}
    for method, entry in data["decoders"].items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.:-]*", method):
            raise ValueError(f"invalid decoder method {method!r}")
        runtime = entry.get("runtime", "linux")
        if runtime not in {"linux", "wine"}:
            raise ValueError(f"{method}: runtime must be linux or wine")
        source = (folder / entry["executable"]).resolve()
        program = entry["program"]
        digest = entry["sha256"]
        args = entry.get("arguments", [])
        if not isinstance(program, str) or not re.fullmatch(r"[\w.-]+\.exe", program, re.I):
            raise ValueError(f"{method}: program must be an executable basename")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"{method}: sha256 must have 64 lowercase hexadecimal digits")
        if not isinstance(args, list) or not all(isinstance(arg, str) and "\x00" not in arg for arg in args):
            raise ValueError(f"{method}: arguments must be a list of strings")
        if _digest(source) != digest:
            raise ValueError(f"{method}: decoder SHA-256 mismatch ({source.name})")
        if runtime == "wine":
            identity = [runtime, "bubblewrap-v1", str(wine), bwrap, digest, args]
        else:
            legacy_prefix = (folder / data["wine_prefix"]).resolve() if "wine_prefix" in data else None
            legacy_wine = str(wine_path) if wine_path else None
            identity = [runtime, legacy_wine, str(legacy_prefix), digest, args]
        contract = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        backend = StageBackend(
            f"{runtime}:{program}", method, contract, entry["transformation"], entry["license"],
            Status.DECODER_VALIDATION_PENDING, _decoder(method, source, digest, args, runtime, wine, bwrap),
            missing_wine if runtime == "wine" else lambda: None, entry.get("authorization", ""), program.lower(),
        )
        validate(backend)
        result[method] = backend
    return result
