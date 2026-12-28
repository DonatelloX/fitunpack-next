"""Client of ``fitunpack-freearc``, the worker around the original FreeArc codecs.

The worker is built from an external checkout by ``native/build-freearc.sh``. It
decodes one stage in a restricted child process and runs no other program.
"""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryFile

from .arc import ArchiveError
from .extract import find_tool
from .process import run_active

API_VERSION = 1
REVISION = "71f3ab3"
# Verified against streams of the unmodified 32-bit encoder: docs/installer-components.md.
METHODS = frozenset({"dict", "exe", "grzip", "lzma", "lzp", "mm", "rep", "tor"})
FARC_METHODS = frozenset({"exe", "lzma", "mm", "ppmd", "rep", "tor"})


def inner_method(method):
    """Name of the codec inside a ``4x4`` wrapper, or None."""
    name, *parameters = method.split(":")
    if name != "4x4":
        return None
    return next((item for item in parameters if item in METHODS | FARC_METHODS | {"rzw"}), None)


def handles(method):
    """Whether the worker decodes this method when it is installed."""
    return method.split(":", 1)[0] in METHODS or inner_method(method) in METHODS


def find_worker():
    tool = find_tool("FITUNPACK_FREEARC", ["fitunpack-freearc"])
    return tool if tool and Path(tool).is_file() else None


def connect():
    """Return the path of a compatible worker, or raise."""
    tool = find_worker()
    if not tool:
        raise ArchiveError("missing dependency (fitunpack-freearc)")
    try:
        answer = subprocess.run(
            [tool, "capabilities"], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=30,
        ).stdout
        found = json.loads(answer)
        identity = found["worker"], found["api_version"], found["revision"]
        methods = frozenset(found["methods"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise ArchiveError(f"{tool}: unusable ({error})") from error
    if identity != ("fitunpack-freearc", API_VERSION, REVISION) or not METHODS <= methods:
        raise ArchiveError(f"{tool}: expected API {API_VERSION}, FreeArc {REVISION}")
    return tool


def decode(method, source, offset, length, target, *, maximum, timeout=14400):
    """Decode one span into the new file ``target``, at most ``maximum`` bytes."""
    if not handles(method):
        raise ArchiveError(f"fitunpack-freearc: no verified decoder for {method}")
    command = [
        connect(), "decode", method, str(source), str(target),
        "--offset", str(offset), "--length", str(length), "--max-size", str(maximum),
    ]
    with TemporaryFile() as errors:
        try:
            run_active(command, timeout=timeout, stdout=subprocess.DEVNULL, stderr=errors)
        except (OSError, subprocess.SubprocessError) as error:
            Path(target).unlink(missing_ok=True)  # A killed worker cannot do it.
            errors.seek(0)
            text = errors.read(4096).decode("utf-8", "replace").strip().removeprefix("error: ")
            raise ArchiveError(f"fitunpack-freearc: {text or error}") from error
