"""Codec families: which names may belong to a known format, and on what evidence.

A method name is a label chosen by whoever made the archive. It selects the
family worth checking and never a decoder. The payload decides the format.
"""

from dataclasses import dataclass
from functools import lru_cache
import json
import os
import re
import subprocess
from tempfile import TemporaryDirectory

from .reconstruction import UnsupportedInput, WorkerError, connect
from .status import Status

# Enough for the first records of a stream. The stages above it decode whole blocks.
PROBE_BYTES = 64 << 20
PROBE_SECONDS = 1800


@dataclass(frozen=True)
class CodecFamily:
    family_id: str
    title: str
    aliases: frozenset  # Names that the backend registers one by one.
    alias_patterns: tuple  # Names that the backend also sends to this decoder.
    similar_patterns: tuple  # Names that only resemble the family: no backend takes them.
    programs: frozenset  # Decoder programs that arc.ini may name for this family.
    format_signatures: tuple
    supported_format_versions: tuple
    subcodecs: tuple  # (record, evidence for its decoder)
    backend: str
    backend_codec: str  # Name in ``farc --json codecs``.
    worker_backend: str  # Identifier in ``fitunpack-recon capabilities``.
    validation_level: str
    auto_eligible: bool = False

    def routed(self, name):
        """Whether the backend sends this method name to the family decoder."""
        name = name.lower()
        return name in self.aliases or any(re.fullmatch(item, name) for item in self.alias_patterns)


XTOOL = CodecFamily(
    "xtool", "XTool",
    # CodecRegistry::with_builtins and CodecRegistry::get in farc 3ab222b.
    aliases=frozenset(
        "xtool xtl xt2 xt2p xt2png xt2z xt2lz4 xt2zstd xt3 xt3p xt3png xt3zp xt3azp xt3lz4 xt3zstd".split()
    ),
    alias_patterns=("xt2.*", "xt3.*", "xtl.*", "xtool.*"),
    similar_patterns=(r"xt\w+",),
    programs=frozenset({"xtool.exe"}),
    format_signatures=("XTL0",),
    supported_format_versions=("XTL0 with the options of XTool 0.7.9",),
    subcodecs=(
        ("zlib", Status.SYNTHETICALLY_VALIDATED), ("preflate", Status.SYNTHETICALLY_VALIDATED),
        ("lz4", Status.SYNTHETICALLY_VALIDATED), ("lz4hc", Status.REAL_SAMPLE_VALIDATED),
        ("reflate", Status.SYNTHETICALLY_VALIDATED), ("png", Status.FIXTURE_UNAVAILABLE),
        ("lz4f", Status.FIXTURE_UNAVAILABLE), ("zstd", Status.FIXTURE_UNAVAILABLE),
        ("lzo", Status.DECODER_UNAVAILABLE), ("oodle", Status.DECODER_UNAVAILABLE),
        ("media", Status.DECODER_UNAVAILABLE), ("gdeflate", Status.DECODER_UNAVAILABLE),
    ),
    backend="farc", backend_codec="xtool", worker_backend="xtool-xtl0",
    validation_level=Status.SYNTHETICALLY_VALIDATED,
)
FAMILIES = (XTOOL,)


@dataclass(frozen=True)
class Candidate:
    """A family that a method name may belong to, and why."""

    family: CodecFamily
    alias: str  # KNOWN, PATTERN or SIMILAR
    program: str = ""  # Named by arc.ini, when the installer is readable.

    @property
    def conflict(self):
        """arc.ini gives the method to a program of another family."""
        return bool(self.program) and self.program not in self.family.programs

    @property
    def declared(self):
        return self.program in self.family.programs


def resolve(method, programs=None):
    """Return the candidate family of an unregistered method, or None.

    ``programs`` maps method names to the decoder that arc.ini declares.
    """
    name = method.split(":", 1)[0].lower()
    program = (programs or {}).get(name, "")
    for family in FAMILIES:
        if name in family.aliases:
            return Candidate(family, "KNOWN", program)
        if family.routed(name):
            return Candidate(family, "PATTERN", program)
        if program in family.programs or any(re.fullmatch(item, name) for item in family.similar_patterns):
            return Candidate(family, "SIMILAR", program)
    return None


@lru_cache(maxsize=4)
def farc_codecs(tool):
    """Names of the decoders that an installed farc reports as available."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("FARC_")}
    try:
        with TemporaryDirectory(prefix="fitunpack-codecs-") as folder:
            data = json.loads(subprocess.check_output(
                [tool, "--json", "codecs"], cwd=folder, env=env, text=True, timeout=10,
                stderr=subprocess.DEVNULL,
            ))
        return frozenset(item["name"] for item in data["codecs"] if item["available"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return frozenset()


def assess_farc(candidate, name, farc):
    """Planner state of a candidate for farc, before its payload was read."""
    family = candidate.family
    if candidate.conflict:
        return Status.UNKNOWN_ALIAS, (
            f"arc.ini assigns {name} to {candidate.program}, which is not a {family.title} decoder"
        )
    if not farc:
        return Status.MISSING_DEPENDENCY, "pinned farc"
    if family.backend_codec not in farc_codecs(farc):
        return Status.DECODER_UNAVAILABLE, f"this farc lists no {family.backend_codec} decoder"
    if not family.routed(name):
        return Status.UNKNOWN_ALIAS, f"resembles {family.title}, but farc has no decoder under this name"
    return Status.KNOWN_FAMILY_UNVALIDATED, f"{family.title} decoder available; payload not checked"


def assess_worker(candidate, name):
    """Planner state of a candidate for the fitunpack-recon worker."""
    family = candidate.family
    if candidate.conflict:
        return Status.UNKNOWN_ALIAS, f"arc.ini assigns {name} to {candidate.program}"
    if candidate.alias == "SIMILAR" and not candidate.declared:
        return Status.UNKNOWN_ALIAS, f"resembles {family.title}, without other evidence"
    try:
        connect().require(family.worker_backend)
    except WorkerError as error:
        return Status.MISSING_DEPENDENCY, str(error)
    return Status.KNOWN_FAMILY_UNVALIDATED, "fitunpack-recon decoder available; payload not checked"


@dataclass(frozen=True)
class Payload:
    """What the start of a decoded stream proves about its format."""

    status: str
    detail: str
    format: str = ""
    method: str = ""
    records: tuple = ()
    complete: bool = False

    def lines(self):
        yield f"Payload format:   {self.format or 'not identified'}"
        if self.method:
            yield f"XTool method:     {self.method}"
        for item in self.records:
            state = item["evidence"] if item["decoder"] else f"NO DECODER ({item['reason']})"
            yield f"Records:          {item['name']} x{item['records']}: {state}"
        if self.format:
            yield f"Scan:             {'whole stream' if self.complete else 'start of the stream only'}"


def judge(scan):
    """Turn a worker scan into a planner state. No result is eligible for --auto."""
    found = dict(
        format=scan["format"], method=scan["method"], records=tuple(scan["records"]),
        complete=scan["complete"],
    )
    if not scan["format"].startswith("xtl0"):
        return Payload(Status.UNKNOWN_FORMAT, f"the stream is not XTL0 ({scan['format']})", **found)
    missing = [item for item in scan["records"] if not item["decoder"]]
    old = [item for item in missing if item["problem"] == "VERSION"]
    if old:
        hint = "; farc with xtl0-generations.patch reads the zlib and LZ4HC records of XTool 0.4 to 0.7.3"
        return Payload(Status.UNSUPPORTED_VERSION, old[0]["reason"] + hint, **found)
    if missing or scan["unsupported"]:
        names = [item["name"] for item in missing] + scan["unsupported"]
        return Payload(Status.UNSUPPORTED_SUBCODEC, "no decoder for " + ", ".join(names), **found)
    part = "every record" if scan["complete"] else f"the first {scan['scanned_bytes'] >> 20} MiB"
    unproven = [item["name"] for item in scan["records"] if item["evidence"] == Status.FIXTURE_UNAVAILABLE]
    note = f"; no independent fixture for {', '.join(unproven)}" if unproven else ""
    return Payload(Status.EXPERIMENTAL, f"decoders found for {part}{note}", **found)


def probe(archive, offset, length, outer, *, limit=PROBE_BYTES, log=None):
    """Decode the start of one block in memory and identify the stream inside it."""
    if log:
        log(f"  reading the payload of {archive.name}; large blocks take minutes")
    try:
        return judge(connect().scan(
            archive, offset=offset, length=length, outer=outer, maximum=limit, timeout=PROBE_SECONDS,
        ))
    except UnsupportedInput as error:
        return Payload(Status.UNSUPPORTED_SUBCODEC, str(error))
    except WorkerError as error:
        text = str(error)
        if text.startswith("missing dependency"):
            return Payload(Status.MISSING_DEPENDENCY, text)
        if text.startswith("fitunpack-recon: xtl0"):
            return Payload(Status.FRAMING_UNSUPPORTED, text, format="XTL0, not readable")
        # The stages above the stream failed, so nothing is known about the stream.
        return Payload(Status.KNOWN_FAMILY_UNVALIDATED, f"payload not read: {text}")


def describe(method, candidate, status, payload=None):
    """Report on one method of a known family, for the archive report."""
    family = candidate.family
    support = {
        Status.MISSING_DEPENDENCY: "MISSING_DEPENDENCY", Status.DECODER_UNAVAILABLE: "UNAVAILABLE",
    }.get(status, "AVAILABLE")
    alias = {"KNOWN": "listed by the backend", "PATTERN": "matched by prefix", "SIMILAR": "not routed"}
    declared = "CONFLICT" if candidate.conflict else "CONFIRMED BY arc.ini" if candidate.declared else "PENDING"
    lines = [
        f"Method:           {method}",
        f"Candidate family: {family.title}",
        f"Candidate format: {', '.join(family.format_signatures)}",
        f"Backend:          {family.backend}",
        f"Family support:   {support}",
        f"Alias:            {alias[candidate.alias]}",
        f"Alias validation: {declared}" + (f" ({candidate.program})" if candidate.program else ""),
    ]
    if payload:
        lines += [*payload.lines(), f"Payload support:  {payload.status}"]
    else:
        lines.append("Payload support:  NOT_VALIDATED")
    eligibility = "YES" if family.auto_eligible else "NO"
    if status == Status.DECODER_VALIDATION_PENDING:
        eligibility = "DECODER VALIDATION PENDING"
    return [*lines, f"Auto eligibility: {eligibility}"]
