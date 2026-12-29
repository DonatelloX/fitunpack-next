"""Descriptors of the backends in ``fitunpack-recon`` and the client of that worker.

The Rust binary embeds the same JSON file. A backend is matched by metadata
format and version. An unknown codec identifier never selects one.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryFile

from . import _native
from .arc import ArchiveError
from .extract import find_tool
from .process import run_active

API_VERSION = 1
EXIT_UNSUPPORTED = 3
# FreeArc methods whose stream is a Precomp PCF file.
PCF_METHODS = frozenset({"precomp", "pref"})

ELIGIBLE = frozenset({"SYNTHETICALLY_VALIDATED", "REAL_SAMPLE_VALIDATED", "SUPPORTED"})


@dataclass(frozen=True)
class ReconstructionBackend:
    backend_id: str
    kind: str  # "split" takes plain text and metadata, "container" one file.
    format_family: str
    supported_versions: tuple
    metadata_format: str
    encoder_available: bool
    decoder_available: bool
    bit_exact_supported: bool
    streaming_supported: bool
    maximum_memory: int | None  # Highest resident bytes measured at the 128 MiB limit.
    validation_status: str
    auto_eligible: bool
    license: str
    implementation: str
    limits: str


@lru_cache(maxsize=1)
def descriptors():
    path = Path(_native.__file__).with_name("deflate_backends.json")
    return tuple(ReconstructionBackend(**item) for item in json.loads(path.read_text())["backends"])


def for_format(format_family, version=None):
    """Validated decoders for exactly this metadata format."""
    return [
        item for item in descriptors()
        if item.format_family == format_family and item.decoder_available
        and item.bit_exact_supported and item.validation_status in ELIGIBLE
        and (version is None or version in item.supported_versions)
    ]


def find_recon():
    tool = find_tool("FITUNPACK_RECON", ["fitunpack-recon"])
    return tool if tool and Path(tool).is_file() else None


class WorkerError(ArchiveError):
    """The worker failed or does not offer what was asked."""


class UnsupportedInput(WorkerError):
    """The input is not in a format that the requested backend decodes."""


class Worker:
    """Contract with an installed ``fitunpack-recon``: see docs/recon-worker.md."""

    def __init__(self, tool):
        self.tool = str(tool)
        self.capabilities = self._call("capabilities", timeout=30)
        found = self.capabilities.get("worker"), self.capabilities.get("api_version")
        if found != ("fitunpack-recon", API_VERSION):
            raise WorkerError(
                f"{self.tool}: expected fitunpack-recon API {API_VERSION}, found {found[0]} API {found[1]}"
            )
        self.backends = {item["id"]: item for item in self.capabilities["backends"]}

    def _call(self, *arguments, timeout):
        with TemporaryFile() as output, TemporaryFile() as errors:
            try:
                run_active(
                    [self.tool, *map(str, arguments)], timeout=timeout, stdout=output, stderr=errors
                )
            except subprocess.CalledProcessError as error:
                errors.seek(0)
                text = errors.read(8192).decode("utf-8", "replace").strip().removeprefix("error: ")
                reason = text.splitlines()[0] if text else f"stopped with exit code {error.returncode}"
                kind = UnsupportedInput if error.returncode == EXIT_UNSUPPORTED else WorkerError
                raise kind(f"fitunpack-recon: {reason}") from error
            except (OSError, subprocess.TimeoutExpired) as error:
                raise WorkerError(f"fitunpack-recon: {error}") from error
            output.seek(0)
            try:
                result = json.loads(output.read())
            except ValueError:
                result = None
            if not isinstance(result, dict):
                raise WorkerError("fitunpack-recon: unreadable answer")
            return result

    def require(self, backend_id):
        """Return a usable, bit-exact backend or explain what is missing."""
        item = self.backends.get(backend_id)
        if not item or not item["available"]:
            raise WorkerError(f"{self.tool} has no backend {backend_id}")
        if not item["bit_exact"] or item["validation"] not in ELIGIBLE:
            raise WorkerError(f"{backend_id}: backend is {item['validation']}")
        return item

    def probe(self, source, offset=0, length=None):
        return self._call("probe", source, *_span(offset, length), timeout=60)

    def scan(self, source, *, offset, length, outer, maximum, timeout):
        """Name the records at the start of an XTL0 stream below the ``outer`` stages."""
        if "xtool-scan" not in self.capabilities.get("commands", ()):
            raise WorkerError("missing dependency (fitunpack-recon 0.3.0 or later)")
        return self._call(
            "xtool-scan", source, *_span(offset, length), *(["--outer", outer] if outer else []),
            "--max-size", maximum, "--timeout", timeout, timeout=timeout + 60,
        )

    def restore_xt09_profile(self, source, target, *, offset, length, size):
        from . import xt09

        if xt09.COMMAND not in self.capabilities.get("commands", ()):
            raise WorkerError("fitunpack-recon has no XTool 0.9 profile command")
        return self._call(
            xt09.COMMAND, source, target, *_span(offset, length),
            "--size", size, "--sha256", xt09.SOLID, timeout=14400,
        )

    def decode(self, backend_id, source, target, *, offset=0, length=None, size=None,
               maximum=None, sha256=None, timeout=14400, unvalidated=False):
        """Decode one self-contained span into the new file ``target``.

        ``unvalidated`` also accepts records without an independent fixture. Use
        it only where the caller checks the output itself.
        """
        self.require(backend_id)
        options = _span(offset, length)
        options += ["--size", size] if size is not None else ["--max-size", maximum]
        options += ["--sha256", sha256] if sha256 else []
        options += ["--allow-unvalidated"] if unvalidated else []
        report = self._call("decode", backend_id, source, target, *options, timeout=timeout)
        if Path(target).stat().st_size != report["size"]:
            raise WorkerError("fitunpack-recon: output size differs from its report")
        return report


def _span(offset, length):
    return ["--offset", offset, *(["--length", length] if length is not None else [])]


def connect():
    """Return the installed worker, or raise when it is missing or incompatible."""
    tool = find_recon()
    if not tool:
        raise WorkerError("missing dependency (fitunpack-recon)")
    return Worker(tool)


def recon_status():
    """Describe the installed worker in one line."""
    tool = find_recon()
    if not tool:
        return "not installed (optional)"
    try:
        worker = Worker(tool)
    except WorkerError as error:
        return f"{tool}: unusable ({error})"
    return f"{tool} {worker.capabilities['version']} (API {API_VERSION})"
