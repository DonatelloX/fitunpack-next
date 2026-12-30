"""Archive-level codec capabilities and read-only compatibility planning."""

import configparser
import hashlib
import platform
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import backends, bcm, families, freearc, oo2rec, rtool, clscodecs, xt09
from .arc import ArchiveError
from .extract import find_tool
from .native import external_programs, external_xtools, pin, rzwb_helper, rzwb_span
from .reconstruction import PCF_METHODS, WorkerError, connect
from .status import Status, Transformation
from .variants import PASS, for_method


READY = frozenset({Status.SUPPORTED, Status.SUPPORTED_WITH_PROFILE})
# A forced decoder may still be tried on these.
UNPROVEN = frozenset({
    Status.RECOGNIZED, Status.FRAMING_VALIDATED, Status.PARTIALLY_IMPLEMENTED,
    Status.FIXTURE_UNAVAILABLE, Status.SYNTHETICALLY_VALIDATED, Status.EXPERIMENTAL,
})


@dataclass(frozen=True)
class Codec:
    family: str
    tool: tuple[str, ...] = ()
    helper: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    variants: tuple[str, ...] = ()
    verified_profile: str = ""
    limits: str = ""
    farc_validated: bool = False
    streaming: bool = True
    # Synthetic evidence only: never selected automatically.
    experimental: bool = False
    format_version: str = ""
    framing_version: str = ""
    validation_level: str = Status.REAL_SAMPLE_VALIDATED
    random_access_required: bool = False
    classification: str = ""
    transformation: str = Transformation.COMPRESSION
    unsupported_reason: str = ""
    # Backends with a decoder, whether or not automatic selection may use it.
    supported_backends: tuple[str, ...] = ()

    @property
    def required_capabilities(self):
        return tuple(name for name in (self.tool[1:] + self.helper[:1]) if name)

    @property
    def rejected(self):
        """No backend can decode this method, whatever is installed."""
        return self.validation_level == Status.UNSUPPORTED


BACKEND_PRIORITY = ("farc", "native")
MKW_SETUP = "91706091e346dd0ebfa0218f7423f94de73f96c45058b9fc29d4ab890e4fd21a"
MKW_ALIASES = {
    f"xt4mkw{i}": Path(f"mkw{folder}/xtool.exe")
    for i, folder in enumerate((1, 2, 3, 2, 4), 1)
}

CODECS = {
    "storing": Codec(
        "FreeArc", farc_validated=True, transformation=Transformation.LOSSLESS, validation_level=Status.SYNTHETICALLY_VALIDATED,
        supported_backends=("farc", "native"),
    ),
    "delta": Codec(
        "Delta", transformation=Transformation.LOSSLESS, limits="8 MiB data blocks (native)", farc_validated=True,
        supported_backends=("farc", "native"),
    ),
    "srep": Codec(
        "SREP", ("FITUNPACK_SREP", "srep"), variants=("m3yf", "m3f:l256"),
        limits="configurable SREP history (farc)", farc_validated=True,
        supported_backends=("farc", "native"),
    ),
    "dispack070": Codec(
        "DisPack", ("FITUNPACK_DISPACK", "fitunpack-dispack"), farc_validated=True,
        transformation=Transformation.LOSSLESS,
        supported_backends=("farc", "native"),
    ),
    "magic2": Codec(
        "Magic2", helper=("cls-magic2_x64.exe", "magic2"),
        verified_profile="pinned LOLZ helper (native)", farc_validated=True,
        supported_backends=("farc", "native"),
    ),
    "magic2l": Codec(
        "Magic2l", helper=("cls-magic2_x64.exe", "magic2"),
        verified_profile="Magic2l via the pinned Magic2 helper",
        supported_backends=("native",),
    ),
    **{
        name: Codec(
            family, helper=(clscodecs.HELPERS[name], name),
            verified_profile="pinned installer codec, native loader", supported_backends=("native",),
        )
        for name, family in (("lollypop", "Lollypop"), ("lollypop2", "Lollypop2"), ("msc", "MSC"))
    },
    "rzs": Codec(
        "Razor", helper=("rz-1.03.7-stdio.exe", "razor"),
        limits="512 MiB decoded per stream (native)", farc_validated=True,
        supported_backends=("farc", "native"),
    ),
    "rzwb": Codec(
        "Razor RZWB", helper=("rz-1.03.7-stdio.exe", "razor"),
        verified_profile="single frame (native)", limits="256 MiB packed frame (native)",
        farc_validated=True, supported_backends=("farc", "native"),
    ),
    "mpzz": Codec(
        "OGGRE", transformation=Transformation.LOSSLESS,
        variants=("OGGRE stream via the pinned farc decoder",), supported_backends=("farc",),
    ),
    "zstdrec": Codec(
        "ZSTDrec", transformation=Transformation.LOSSLESS, streaming=False,
        supported_backends=("native",), random_access_required=True,
        limits="Zstandard 1.5.2, 256 MiB per frame",
    ),
    "4x4": Codec(
        "FreeArc parallel wrapper", variants=("b128mb:rzw", "synthetic FreeArc codecs"),
        limits="the wrapped codec decides", supported_backends=("farc", "native"),
    ),
    **{
        name: Codec(
            f"FreeArc {title}", experimental=True, format_version="FreeArc 0.67",
            transformation=transformation, validation_level=Status.SYNTHETICALLY_VALIDATED,
            limits="native decoding requires fitunpack-freearc" if name in freearc.METHODS
            else "no native decoder: the original relies on 32-bit pointers",
            supported_backends=tuple(
                backend for backend, names in (("farc", freearc.FARC_METHODS), ("native", freearc.METHODS))
                if name in names
            ),
            unsupported_reason="verified with the original encoder on synthetic data; no complete real archive",
        )
        for name, title, transformation in (
            ("lzma", "LZMA", Transformation.COMPRESSION),
            ("ppmd", "PPMd", Transformation.COMPRESSION),
            ("grzip", "GRZip", Transformation.COMPRESSION),
            ("tor", "Tornado", Transformation.COMPRESSION),
            ("lzp", "LZP", Transformation.LOSSLESS),
            ("dict", "Dict", Transformation.LOSSLESS),
            ("rep", "REP", Transformation.LOSSLESS),
            ("mm", "MM", Transformation.LOSSLESS),
            ("exe", "BCJ x86", Transformation.LOSSLESS),
        )
    },
    "xt2u": Codec(
        "XTool XTL0", variants=("synthetic zlib", "synthetic preflate", "synthetic LZ4/LZ4HC", "official XTool zlib, preflate and Reflate"),
        experimental=True, transformation=Transformation.LOSSLESS,
        format_version="0.4 and later", framing_version="XTL0, with or without GUID",
        validation_level=Status.SYNTHETICALLY_VALIDATED, supported_backends=("farc",),
        unsupported_reason="only test streams are verified, official encoder included; no complete real archive",
        limits="streams of XTool 0.4 to 0.7.3 need farc with xtl0-generations.patch",
    ),
    "xt": Codec(
        "XTool legacy", variants=("0.9 literal chunks",), experimental=True,
        transformation=Transformation.LOSSLESS,
        format_version="0.9", framing_version="u32 chunk size 0x08000000",
        validation_level=Status.PARTIALLY_IMPLEMENTED, supported_backends=("farc",),
        unsupported_reason=(
            "no real container is verified; Reflate data (codec 1) is proven with the official "
            "encoder and codec 0 records have no decoder"
        ),
    ),
    **{
        name: Codec(
            "Precomp PCF", variants=("0.4.8 without compression",), experimental=True,
            transformation=Transformation.LOSSLESS,
            format_version="0.4.8", framing_version="PCF", validation_level=Status.SYNTHETICALLY_VALIDATED,
            limits="requires fitunpack-recon; PCF files without on-the-fly compression (native)",
            supported_backends=("farc", "native"),
            unsupported_reason="only synthetic PCF files are verified; no complete real archive",
        )
        for name in sorted(PCF_METHODS)
    },
    "ktsr": Codec(
        "KTSR transform", streaming=False, validation_level=Status.UNSUPPORTED,
        transformation=Transformation.CRYPTOGRAPHIC,
        classification="cryptographic transform (keyed worker); protective purpose not established",
        unsupported_reason="keyed transformation without a public, authorized implementation",
    ),
    **{
        name: Codec(
            "XTool XTL0", variants=("Zstandard with corrections",),
            transformation=Transformation.LOSSLESS,
            verified_profile=MKW_SETUP, limits="128 MiB transformed frame (native)",
            framing_version="XTL0", supported_backends=("native",),
        )
        for name in MKW_ALIASES
    },
}

FARC_VALIDATED = frozenset(
    name for name, codec in CODECS.items() if codec.farc_validated and not codec.experimental
)
EXPERIMENTAL = frozenset(name for name, codec in CODECS.items() if codec.experimental)
FARC_EXACT_METHODS = frozenset({"4x4:b128mb:rzw", "mpzz"})


def assess(method, aliases, helper_dir, helper_error):
    """Return whether the checked prerequisites are present and a diagnostic."""
    name = method.split(":", 1)[0]
    codec = CODECS.get(name)
    if codec is None or name in {"xt2u", "xt", "ktsr", "4x4"} or name in MKW_ALIASES:
        if name in aliases:
            return False, (
                f"unverified XTool profile (arc.ini helper {aliases[name]}; "
                "helper and stream must be validated during extraction)"
            )
        if name == "xt2u":
            return False, "recognized, unsupported (no validated xt2u profile)"
        if name == "ktsr":
            return False, "KTSR worker declares a keyed transform; unsupported"
        if name == "xt":
            return False, "XTool 0.9 framing unsupported by the fitunpack decoder"
        return False, "unrecognized native method"
    if codec.tool:
        env, tool = codec.tool
        if not find_tool(env, [tool]):
            return False, f"missing dependency ({tool})"
    if name in clscodecs.HELPERS and clscodecs.missing(name):
        return False, f"missing dependency ({', '.join(clscodecs.missing(name))})"
    if codec.helper:
        filename, profile = codec.helper
        if (
            not sys.platform.startswith("linux")
            or platform.machine().lower() not in ("x86_64", "amd64")
        ):
            return False, "unsupported decoder platform (requires Linux x86-64)"
        if helper_error:
            return False, helper_error
        path = rzwb_helper(helper_dir) if name == "rzwb" else helper_dir / filename
        if not path.is_file():
            hint = " or FITUNPACK_RZWB_HELPER" if name == "rzwb" else ""
            return False, f"missing dependency ({filename}{hint})"
        try:
            pin(path, profile)
        except ArchiveError:
            return False, f"unsupported decoder version ({filename}, SHA-256 mismatch)"
    return True, f"supported method ({codec.family}); payload unverified"


def declared_programs(directory):
    """Decoder programs named by an extracted arc.ini, or nothing when it is unreadable."""
    ini = Path(directory) / "tmp/arc.ini"
    try:
        return external_programs(ini) if ini.is_file() else {}
    except (OSError, ValueError, configparser.Error):
        return {}


def installer_helpers(setup, directory):
    """Extract arc.ini and the pinned helpers. Return the XTool aliases and an error."""
    tool = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
    if setup is None:
        return {}, "missing dependency (setup.exe)"
    if tool is None:
        return {}, "missing dependency (innoextract)"
    includes = ["--include", "tmp/arc.ini"]
    for filename in sorted({codec.helper[0] for codec in CODECS.values() if codec.helper}):
        includes += ["--include", f"tmp/{filename}"]
    includes += ["--include", f"tmp/{oo2rec.LIBRARY_NAME}"]
    try:
        subprocess.run(
            [tool, "--silent", "--output-dir", str(directory), *includes, str(setup)], check=True,
        )
        return external_xtools(Path(directory) / "tmp/arc.ini"), None
    except (
        OSError, subprocess.CalledProcessError, configparser.Error, ValueError, ArchiveError
    ) as error:
        return {}, f"installer metadata unverified ({error})"


def check_compatibility(archives, setup, *, farc=None, mode="native", log=print, on_plan=None, payload=False):
    """Inspect method declarations and pinned installer helpers without decoding."""
    from .postprocess import postprocess_plan

    archives = list(archives)
    setup_id = profile_id(setup)
    tool = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
    with TemporaryDirectory(prefix="fitunpack-check-") as directory:
        helper_dir = Path(directory) / "tmp"
        aliases, helper_error = installer_helpers(setup, directory)
        programs = declared_programs(directory)
        if helper_error and mode in {"auto", "native"}:
            log(f"  {helper_error}")
        ready = True
        selections, report, payloads = {}, [], {}
        for archive, selected, rows in archive_plans(
            archives, farc=farc, aliases=aliases, helper_dir=helper_dir,
            helper_error=helper_error, setup_id=setup_id, mode=mode,
            programs=programs, payloads=payloads,
            probe=partial(families.probe, log=log) if payload else None,
        ):
            log(f"Archive: {archive.name}")
            for index, method, rust, builtin in rows:
                log(
                    f"  block {index} {method}: farc {rust}, "
                    f"native {builtin}; selected {selected or '-'}"
                )
            if mode == "external":
                log("  External decoder capabilities cannot be established from metadata.")
            log(f"  Archive backend: {selected or '-'}")
            readiness = "supported" if selected else "unverified or blocked"
            if selected == "farc" and any(row[2].status == Status.DECODER_VALIDATION_PENDING for row in rows):
                readiness = "decoder will check XTool payload during extraction"
            if selected == "native" and any(row[3].status == Status.DECODER_VALIDATION_PENDING for row in rows):
                readiness = "native decoder validation pending until extraction"
            log(f"  Extraction readiness: {readiness}")
            if mode != "external":
                report_mode = "native" if mode == "farc" and selected == "native" else mode
                report += report_lines(archive, selected, rows, report_mode, programs, payloads)
                report += payload_advice(archive, selected, rows, payloads)
            ready = ready and selected is not None
            selections[archive] = selected
        if report:
            log("ARCHIVE COMPATIBILITY REPORT")
            for line in report:
                log(line)
        operation = postprocess_plan(
            setup_id,
            (entry.path for _, info in archives for block in info.blocks for entry in block.files),
        )
        if operation:
            log(f"POSTPROCESS_REQUIRED {operation.name}")
            missing_tools = not tool or (
                operation.name == "MKW reconstruction"
                and not find_tool("FITUNPACK_HPATCHZ", ["hpatchz"])
            ) or (
                operation.name in {"Odyssey resource reconstruction", "VCDIFF resource reconstruction"}
                and not find_tool("", ["g++"])
            ) or (
                operation.name in {"VCDIFF resource reconstruction", "VCDIFF x2n reconstruction"}
                and not find_tool("FITUNPACK_XDELTA3", ["xdelta3"])
            )
            if operation.name == "inner pack reconstruction":
                from .innerpack import missing_tools as inner_missing

                absent = inner_missing()
                if absent:
                    log(f"  missing dependency ({', '.join(absent)})")
                    missing_tools = True
            if operation.name == "MKW reconstruction":
                from .reconstruct import folder_zstd_dependency

                try:
                    folder_zstd_dependency()
                except ArchiveError as error:
                    log(f"  {error}")
                    missing_tools = True
            if operation.status != "SUPPORTED_WITH_PROFILE" or missing_tools:
                status = "MISSING_DEPENDENCY" if missing_tools else operation.status
                log(f"POSTPROCESS_UNSUPPORTED {operation.name} ({status})")
                ready = False
        if ready and on_plan:
            on_plan(setup_id, selections)
        return ready


@dataclass(frozen=True)
class Assessment:
    status: str
    detail: str = ""

    @property
    def ready(self):
        return self.status in READY

    def __str__(self):
        return f"{self.status} ({self.detail})" if self.detail else self.status


def profile_id(setup):
    if setup is None:
        return ""
    digest = hashlib.sha256()
    with setup.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def methods(info):
    for index, block in enumerate(info.blocks, 1):
        if block.packed_size:
            for stage, method in enumerate(reversed(block.method.split("+"))):
                yield index, block, stage, method


def farc_assessment(method, farc, programs=None):
    name = method.split(":", 1)[0]
    codec = CODECS.get(name)
    if codec is None or (name == "xt2u" and (programs or {}).get(name)):
        candidate = families.resolve(method, programs)
        if candidate:
            return Assessment(*families.assess_farc(candidate, name, farc))
    if name in FARC_VALIDATED or method in FARC_EXACT_METHODS:
        # The dependency matters only when installing it would unblock the method.
        return Assessment(Status.SUPPORTED) if farc else Assessment(Status.MISSING_DEPENDENCY, "pinned farc")
    inner = freearc.inner_method(method)
    if inner in freearc.FARC_METHODS:
        return Assessment(CODECS[inner].validation_level, CODECS[inner].unsupported_reason)
    if name in EXPERIMENTAL and "farc" in codec.supported_backends:
        return Assessment(codec.validation_level, codec.unsupported_reason)
    if codec is None:
        if program := (programs or {}).get(name):
            return Assessment(Status.DECODER_UNAVAILABLE, f"arc.ini declares {program}; farc has no decoder for {name}")
        return Assessment(Status.UNKNOWN, "method not in the registry")
    if codec.rejected:
        return Assessment(codec.validation_level, codec.unsupported_reason)
    return Assessment(Status.DECODER_UNAVAILABLE, "no validated decoder for this method and parameters")


def native_assessment(method, aliases, helper_dir, helper_error, programs=None):
    added = backends.find(method)
    if added:
        name = method.split(":", 1)[0]
        if added.declared_program and (programs or {}).get(name) != added.declared_program:
            return Assessment(Status.MISSING_DEPENDENCY, f"arc.ini must declare {added.declared_program} for {name}")
        return Assessment(*backends.assess(added))
    name = method.split(":", 1)[0]
    if name == "mpzz":
        return Assessment(Status.DECODER_UNAVAILABLE, "uses the pinned farc OGGRE decoder")
    if name == "zstdrec" and method != name:
        return Assessment(Status.UNSUPPORTED, "ZSTDrec method parameters are unverified")
    if method == "zstdrec":
        from .zstdrec import library

        try:
            library()
        except ArchiveError as error:
            status = Status.MISSING_DEPENDENCY if str(error).startswith("missing dependency") else Status.UNSUPPORTED_VERSION
            return Assessment(status, str(error))
        return Assessment(Status.SUPPORTED, "native ZSTDrec with Zstandard 1.5.2")
    if method in PCF_METHODS:
        try:
            connect().require("precomp")
        except WorkerError as error:
            return Assessment(Status.MISSING_DEPENDENCY, str(error))
        # Forced with --native only, until a complete real archive has been decoded.
        return Assessment(CODECS[method].validation_level, CODECS[method].unsupported_reason)
    if bcm.handles(method):
        return Assessment(Status.SUPPORTED, "bundled BCM 1.25 decoder")
    if freearc.handles(method):
        try:
            freearc.connect()
        except ArchiveError as error:
            return Assessment(Status.MISSING_DEPENDENCY, str(error))
        codec = CODECS[freearc.inner_method(method) or method.split(":", 1)[0]]
        return Assessment(codec.validation_level, codec.unsupported_reason)
    name = method.split(":", 1)[0]
    codec = CODECS.get(name)
    candidate = families.resolve(method, programs) if codec is None or name == "xt2u" else None
    if candidate:
        return Assessment(*families.assess_worker(candidate, name))
    supported, detail = assess(method, aliases, helper_dir, helper_error)
    if codec and name not in freearc.METHODS and name in freearc.FARC_METHODS:
        return Assessment(Status.DECODER_UNAVAILABLE, codec.limits)
    if name == "4x4":
        return Assessment(Status.DECODER_UNAVAILABLE, "no native decoder for the wrapped codec")
    if supported:
        status = Status.SUPPORTED
    elif codec and codec.rejected:
        status = codec.validation_level
    elif detail.startswith("missing dependency"):
        status = Status.MISSING_DEPENDENCY
    elif name in aliases:
        status = Status.RECOGNIZED
    elif codec is None:
        if program := (programs or {}).get(name):
            return Assessment(
                Status.DECODER_UNAVAILABLE,
                f"arc.ini declares {program}; no native stage decoder is configured for {name}",
            )
        status = Status.UNKNOWN
    elif name == "xt":
        status = Status.FRAMING_UNSUPPORTED
    elif "native" not in codec.supported_backends or name in MKW_ALIASES:
        status = Status.DECODER_UNAVAILABLE
    else:
        status = Status.UNSUPPORTED
    return Assessment(status, detail)


# Most useful answer first, when the backends disagree about a method.
REPORT_ORDER = (
    Status.SUPPORTED, Status.SUPPORTED_WITH_PROFILE, Status.DECODER_VALIDATION_PENDING,
    Status.UNSUPPORTED_VERSION,
    Status.UNSUPPORTED_SUBCODEC, Status.EXPERIMENTAL, Status.REAL_SAMPLE_VALIDATED,
    Status.SYNTHETICALLY_VALIDATED, Status.PARTIALLY_IMPLEMENTED, Status.FIXTURE_UNAVAILABLE,
    Status.FRAMING_VALIDATED, Status.KNOWN_FAMILY_UNVALIDATED, Status.RECOGNIZED,
    Status.MISSING_DEPENDENCY, Status.UNSUPPORTED, Status.FRAMING_UNSUPPORTED,
    Status.DECODER_UNAVAILABLE, Status.UNKNOWN_ALIAS, Status.UNKNOWN,
)


def report_lines(archive, selected, rows, mode="auto", programs=None, payloads=None):
    """Describe every method of a chain, including all the blocking ones."""
    results = {}
    for _, method, rust, builtin in rows:
        options = [(name, result) for name, result in (("farc", rust), ("native", builtin))
                   if mode in {"auto", name}]
        best = min(options, key=lambda item: (
            REPORT_ORDER.index(item[1].status), item[0] != selected,
        ))
        # The same method can fail in one block only, as with RZWB framing.
        if method not in results or results[method][0][1].ready:
            results[method] = best, options
    width = max([len("Method"), *map(len, results)])
    lines = [f"{archive.name}:", f"  {'Method':<{width}}  {'Backend':<7}  Status"]
    blocking = {}
    for method, (best, options) in results.items():
        backend, result = best
        will_validate = result.status == Status.DECODER_VALIDATION_PENDING
        if not result.ready and not (selected == backend and will_validate):
            blocking[method] = options
            if not will_validate and result.status not in UNPROVEN | {
                Status.MISSING_DEPENDENCY, Status.KNOWN_FAMILY_UNVALIDATED,
            }:
                backend = "none"
        lines.append(f"  {method:<{width}}  {backend:<7}  {result.status}")
    lines.append(f"  Blocking methods: {len(blocking)}")
    for method, (best, _) in results.items():
        payload = (payloads or {}).get((archive, method))
        if selected and method not in blocking and payload:
            candidate = families.resolve(method, programs)
            if candidate:
                lines += [f"    {line}" for line in families.describe(method, candidate, best[1].status, payload)]
    for method, options in blocking.items():
        lines.append(f"  {method}:")
        for backend, result in options:
            lines.append(f"    {backend}: {result}")
        codec = CODECS.get(method.split(":", 1)[0])
        payload = (payloads or {}).get((archive, method))
        candidate = families.resolve(method, programs) if codec is None or payload else None
        if candidate:
            lines += [
                f"    {line}" for line in
                families.describe(method, candidate, results[method][0][1].status, payload)
            ]
            if not payload and not candidate.conflict and candidate.alias != "SIMILAR":
                lines.append("    To identify the payload: --check-compatibility --probe-payload")
            continue
        if codec and codec.classification:
            lines.append(f"    Classification: {codec.classification}")
        for variant in for_method(method):
            lines.append(f"    {variant.title} {variant.format_version}: {variant.status}")
            lines += [
                f"      {part}: {state}" for part, state in variant.parts if state != PASS
            ]
    if not selected and not blocking:
        lines.append("  No single backend is ready for the whole chain.")
    return lines


def payload_advice(archive, selected, rows, payloads):
    """Name the decoders to force when every blocking payload was read and can be decoded."""
    if selected or not any(key[0] == archive for key in payloads):
        return []
    usable = [
        f"--{backend}" for backend, column in (("farc", 2), ("native", 3))
        if all(row[column].ready or row[column].status == Status.EXPERIMENTAL for row in rows)
    ]
    if not usable:
        return []
    return [f"  To extract with an experimental decoder and full CRC checks: {' or '.join(usable)}"]


def blocked_message(plans, *, farc, helper_error, programs=None):
    """Explain every archive without a backend, or return None."""
    blocked, rejected, unknown, stopped = [], False, False, False
    # Forced modes apply to every archive, so one hard failure rules a mode out.
    usable = {"farc": bool(farc), "native": not helper_error}
    for archive, selected, rows in plans:
        for _, _, rust, builtin in rows:
            # Nothing suggests that any decoder, external ones included, reads these.
            unknown |= {rust.status, builtin.status} <= {Status.UNKNOWN, Status.UNKNOWN_ALIAS}
            for backend, result in (("farc", rust), ("native", builtin)):
                if not result.ready and result.status not in UNPROVEN:
                    usable[backend] = False
        if selected:
            continue
        names = rejected_methods(method for _, method, _, _ in rows)
        if names:
            rejected = True
            blocked.append(
                f"{archive.name}: cannot be extracted: "
                + "; ".join(f"{name} requires a {CODECS[name].unsupported_reason}" for name in names)
            )
        else:
            held = unvalidated_methods(rows)
            stopped |= bool(held)
            blocked.append(f"{archive.name}: " + (
                f"stopped on purpose: no validated decoder for {', '.join(held)}"
                if held else "no compatible backend"
            ))
        blocked += report_lines(archive, selected, rows, programs=programs)[1:]
    if not blocked:
        return None
    if helper_error:
        blocked.append(f"  {helper_error}")
    if stopped:
        blocked.append(
            "This is a safety stop, not a malfunction: a decoder exists, but no test proves that "
            "it reads this data. No archive was extracted."
        )
    if not rejected:
        flags = [f"--{backend}" for backend in ("native", "farc") if usable[backend]]
        if not unknown:
            flags.append("--external")
    if not rejected and flags:
        blocked.append(f"to force one decoder without this check, try: {', '.join(flags)}")
    return "\n".join(blocked)


def unvalidated_methods(rows):
    """Name the blocking methods when each one has a decoder that is only unproven."""
    names = {}
    for _, method, rust, builtin in rows:
        if rust.ready or builtin.ready:
            continue
        if not {rust.status, builtin.status} & (UNPROVEN | {Status.KNOWN_FAMILY_UNVALIDATED}):
            return []
        names[method.split(":", 1)[0]] = None
    return list(names)


def rejected_methods(declared):
    names = dict.fromkeys(
        method.split(":", 1)[0] for method in declared if not backends.find(method)
    )
    return [name for name in names if name in CODECS and CODECS[name].rejected]


def forced_message(archives):
    """Explain the archives that even a forced pinned decoder cannot read."""
    blocked = []
    for archive, info in archives:
        names = rejected_methods(method for _, _, _, method in methods(info))
        if names:
            blocked.append("; ".join(
                f"{archive.name}: {name} is unsupported: {CODECS[name].unsupported_reason}"
                for name in names
            ))
    return "\n".join(blocked) or None


def preflight(archives, setup, *, farc, automatic):
    """Return why extraction cannot start, or None. Reads metadata and helpers only."""
    archives = list(archives)
    if not automatic:
        return forced_message(archives)
    with TemporaryDirectory(prefix="fitunpack-preflight-") as directory:
        aliases, helper_error = installer_helpers(setup, directory)
        programs = declared_programs(directory)
        return blocked_message(archive_plans(
            archives, farc=farc, aliases=aliases, helper_dir=Path(directory) / "tmp",
            helper_error=helper_error, setup_id=profile_id(setup), mode="auto", programs=programs,
        ), farc=farc, helper_error=helper_error, programs=programs)


def archive_plans(
    archives, *, farc, aliases, helper_dir, helper_error, setup_id, mode, completed=(),
    programs=None, probe=None, payloads=None,
):
    """Assess whole archives in dependency order, using CRC-checked metadata.

    ``probe`` also reads the start of the payloads of known families. Its
    results go to ``payloads``, by archive and method.
    """
    from .native import helper_names

    providers = set()
    for archive, info in sorted(archives, key=lambda pair: not helper_names(pair[1])):
        rows = []
        own_helpers = helper_names(info)
        rtool_profile = None
        if rtool.matches(setup_id, info):
            try:
                oo2rec.checked_library(helper_dir / oo2rec.LIBRARY_NAME)
            except FileNotFoundError:
                rtool_profile = Assessment(Status.MISSING_DEPENDENCY, f"missing {oo2rec.LIBRARY_NAME}")
            except (OSError, ArchiveError) as error:
                rtool_profile = Assessment(Status.UNSUPPORTED_VERSION, str(error))
            else:
                rtool_profile = Assessment(
                    Status.SUPPORTED_WITH_PROFILE, "pinned RTool Oodle 7 profile",
                )
        xt09_profile = None
        if xt09.matches(setup_id, info):
            from .reconstruction import WorkerError, connect

            try:
                worker = connect()
            except WorkerError as error:
                xt09_profile = Assessment(Status.MISSING_DEPENDENCY, str(error))
            else:
                if xt09.COMMAND in worker.capabilities.get("commands", ()):
                    xt09_profile = Assessment(
                        Status.SUPPORTED_WITH_PROFILE, "CRC-validated XTool 0.9 profile",
                    )
                else:
                    xt09_profile = Assessment(
                        Status.MISSING_DEPENDENCY, "fitunpack-recon has no XTool 0.9 profile command",
                    )
        for index, block, stage, method in methods(info):
            name = method.split(":", 1)[0]
            rust = farc_assessment(method, farc, programs)
            family_decoder_available = rust.status == Status.KNOWN_FAMILY_UNVALIDATED
            if xt09_profile and method == xt09.METHOD:
                builtin = xt09_profile
            elif rtool_profile and method in rtool.METHODS and not backends.find(method):
                builtin = rtool_profile
            elif name in MKW_ALIASES and setup_id == MKW_SETUP and aliases.get(name) == MKW_ALIASES[name]:
                helper = aliases[name]
                needed = {helper.as_posix().lower(), helper.with_name("libzstd.dll").as_posix().lower()}
                if needed <= providers:
                    builtin = Assessment("SUPPORTED_WITH_PROFILE", "XTL0/Zstandard helpers pinned at decode time")
                else:
                    builtin = Assessment("MISSING_DEPENDENCY", f"helper archive providing {helper.parent}")
            else:
                builtin = native_assessment(method, aliases, helper_dir, helper_error, programs)
                found = probe and probe_payload(
                    archive, block, stage, method, (rust, builtin), programs, payloads, probe,
                )
                if found:
                    rust, builtin = found
            if (
                mode == "auto" and family_decoder_available
                and rust.status in {Status.KNOWN_FAMILY_UNVALIDATED, Status.EXPERIMENTAL}
            ):
                candidate = families.resolve(method, programs)
                if candidate and candidate.family is families.XTOOL and candidate.declared:
                    rust = Assessment(Status.DECODER_VALIDATION_PENDING, "XTool payload checked during extraction")
            if stage == 0 and name == "rzwb":
                try:
                    rzwb_span(archive, block.offset, block.packed_size)
                except ArchiveError as error:
                    builtin = Assessment(Status.FRAMING_UNSUPPORTED, str(error))
            rows.append((index, method, rust, builtin))
        ready = {
            "farc": bool(farc) and all(row[2].ready for row in rows),
            "native": not helper_error and all(row[3].ready for row in rows),
        }
        candidates = BACKEND_PRIORITY if mode == "auto" else (mode,)
        selected = next((backend for backend in candidates if ready.get(backend)), None)
        if not selected and mode == "auto" and farc and all(
            row[2].ready or row[2].status == Status.DECODER_VALIDATION_PENDING for row in rows
        ):
            selected = "farc"
        native_allowed = mode in {"auto", "native"} or (mode == "farc" and farc and rtool_profile)
        if not selected and native_allowed and not helper_error and all(
            row[3].ready or row[3].status == Status.DECODER_VALIDATION_PENDING for row in rows
        ):
            selected = "native"
        if selected or archive in completed:
            providers.update(own_helpers)
        yield archive, selected, rows


def probe_payload(archive, block, stage, method, results, programs, payloads, probe):
    """Replace the assessments of one known family by what its payload shows."""
    name = method.split(":", 1)[0]
    candidate = families.resolve(method, programs)
    if not candidate or candidate.conflict or (candidate.alias == "SIMILAR" and not candidate.declared):
        return None
    if CODECS.get(name) and name != "xt2u":
        return None
    chain = block.method.split("+")
    found = probe(archive, block.offset, block.packed_size, "+".join(chain[len(chain) - stage:]))
    previous = payloads.get((archive, method))
    # One archive can hold several streams of a method: the worst one counts.
    if previous is None or previous.status == Status.EXPERIMENTAL:
        payloads[archive, method] = found
    result = Assessment(found.status, found.detail)
    usable = {Status.KNOWN_FAMILY_UNVALIDATED, *UNPROVEN}
    return tuple(result if item.status in usable else item for item in results)


def find_farc(*, pinned):
    from .native import pinned_farc

    tool = find_tool("FITUNPACK_FARC", ["farc"])
    if tool:
        tool = str(Path(tool).expanduser().resolve())
        if not pinned or pinned_farc(tool):
            return tool
    return None


def report_farc(*, log=print):
    import json
    import os

    from .native import farc_revision

    tool = find_farc(pinned=False)
    if not tool:
        log("  MISSING farc (PATH or FITUNPACK_FARC)")
        return
    log(f"  farc         {tool}")
    revision = farc_revision(tool)
    log(f"  farc commit  {revision or 'unknown SHA-256'}")
    env = {key: value for key, value in os.environ.items() if not key.startswith("FARC_")}
    try:
        with TemporaryDirectory(prefix="fitunpack-doctor-") as cwd:
            options = dict(cwd=cwd, env=env, text=True, timeout=10)
            log("  " + subprocess.check_output([tool, "--version"], **options).strip())
            data = json.loads(subprocess.check_output([tool, "--json", "codecs"], **options))
        names = {codec["name"] for codec in data["codecs"] if codec["available"]}
        log("  farc registered codecs: " + ", ".join(sorted(names)))
        if revision:
            log("  farc auto allowlist: " + ", ".join(sorted(FARC_VALIDATED | FARC_EXACT_METHODS)))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        log(f"  farc diagnostics unavailable: {error}")
