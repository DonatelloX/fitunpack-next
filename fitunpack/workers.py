"""Compile bundled native bridges on first use and cache successful builds."""

import hashlib
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

from . import _native
from .arc import ArchiveError


_COMMANDS = {
    "yaz0_level1": ["g++", "-std=c++17", "-O3", "-Wall", "-Wextra", "{source}", "-o", "{output}"],
    "oodle7": ["g++", "-std=c++17", "-O2", "-maccumulate-outgoing-args", "-pthread", "{source}", "-o", "{output}"],
    "bcm": ["g++", "-std=c++17", "-O3", "-Wall", "-Wextra", "{source}", "-o", "{output}"],
    "crc": ["g++", "-O3", "-shared", "-fPIC", "{source}", "-o", "{output}"],
    "razor": [
        "g++",
        "-std=c++17",
        "-O2",
        "-maccumulate-outgoing-args",
        "-pthread",
        "{source}",
        "-o",
        "{output}",
    ],
    "magic2": [
        "g++",
        "-std=c++17",
        "-O2",
        "-maccumulate-outgoing-args",
        "-pthread",
        "{source}",
        "-o",
        "{output}",
    ],
    "zstd_bridge": [
        "g++",
        "-std=c++17",
        "-O2",
        "-maccumulate-outgoing-args",
        "-pthread",
        "{source}",
        "-o",
        "{output}",
        "-lzstd",
    ],
    "folder_zstd": [
        "cc",
        "-O2",
        "{source}",
        "-pthread",
        "-lzstd",
        "-o",
        "{output}",
    ],
}
_PE_WORKERS = {"oodle7", "razor", "magic2", "zstd_bridge"}


def worker(name, log=print) -> Path:
    if name not in _COMMANDS:
        raise ArchiveError(f"unknown native worker: {name}")
    machine = platform.machine().lower()
    if not sys.platform.startswith("linux"):
        raise ArchiveError(f"native worker {name} is unsupported on {sys.platform}")
    if name in _PE_WORKERS and machine not in ("x86_64", "amd64"):
        raise ArchiveError(
            f"native worker {name} is supported only on Linux x86_64/amd64"
        )

    source_root = Path(_native.__file__).parent
    source = source_root / (name + (".c" if name == "folder_zstd" else ".cpp"))
    dependencies = [source]
    if name in _PE_WORKERS:
        dependencies.append(source_root / "pe_image.hpp")
    try:
        digest = hashlib.sha256()
        for path in dependencies:
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    except OSError as error:
        raise ArchiveError(
            f"native worker source missing for {name}: {error}"
        ) from error
    command_template = _COMMANDS[name]
    digest.update(sys.platform.encode())
    digest.update(machine.encode())
    digest.update("\0".join(command_template).encode())

    cache_root = (
        Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        / "fitunpack"
        / "bridges"
        / digest.hexdigest()
    )
    output = cache_root / ("crc.so" if name == "crc" else name)
    if output.is_file():
        return output

    compiler = shutil.which(command_template[0])
    if not compiler:
        raise ArchiveError(
            f"cannot build native worker {name}: compiler {command_template[0]} not found"
        )
    cache_root.mkdir(parents=True, exist_ok=True)
    temporary = cache_root / f".{output.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    command = [
        compiler
        if value == command_template[0]
        else str(source)
        if value == "{source}"
        else str(temporary)
        if value == "{output}"
        else value
        for value in command_template
    ]
    log("  $ " + " ".join(command))
    try:
        subprocess.run(command, check=True)
        if not temporary.is_file():
            raise ArchiveError(f"compiler did not produce native worker {name}")
        os.replace(temporary, output)
    except subprocess.CalledProcessError as error:
        raise ArchiveError(
            f"failed to build native worker {name}; required headers and libraries must be installed"
        ) from error
    except OSError as error:
        raise ArchiveError(f"failed to build native worker {name}: {error}") from error
    finally:
        temporary.unlink(missing_ok=True)
    return output
