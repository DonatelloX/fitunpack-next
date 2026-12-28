"""Compatibility by format variant and version, with the evidence for each part.

A method name only selects the variants worth describing. The container found in
the decoded stream decides which one applies.
"""

from dataclasses import dataclass

from . import families
from .status import Status, Transformation

PASS, MISSING, INCOMPLETE, REFUSED = "PASS", "MISSING", "INCOMPLETE", "NOT_IMPLEMENTED"


@dataclass(frozen=True)
class Variant:
    variant_id: str
    title: str
    methods: tuple
    format_version: str
    transformation: str
    status: str
    parts: tuple  # (part, PASS | MISSING | INCOMPLETE | NOT_IMPLEMENTED)
    backends: tuple = ()
    reason: str = ""
    missing_dependencies: tuple = ()
    missing_fixtures: tuple = ()
    license_limits: str = ""
    families: tuple = ()  # Families whose unregistered aliases may carry this variant.
    automatic: bool = False


XTL0_FIXTURES = ("streams from a complete, authorized archive",)


def xtl0(name, title, version, *, patched=False):
    """One XTL0 generation. See docs/codec-resolution.md for their differences."""
    return Variant(
        name, title, ("xt2u",), version, Transformation.LOSSLESS, Status.SYNTHETICALLY_VALIDATED,
        (
            ("Framing parser", PASS), ("Literal records", PASS), ("zlib records", PASS),
            ("preflate records", PASS), ("LZ4HC records", PASS),
            # The official XTool releases with GUID (0.4 and 0.5) are not published.
            ("Reflate fixtures", MISSING if name == "xtl0-guid" else PASS),
            ("Deduplicated streams", MISSING), ("Bit-exact validation", PASS),
            ("Complete real archive", MISSING),
        ),
        ("farc", "fitunpack-recon") if name in ("xtl0", "xtl0-guid") else ("farc",),
        reason="verified on test streams only, official encoder included", families=("xtool",),
        missing_dependencies=("farc with xtl0-generations.patch",) if patched else (),
        missing_fixtures=XTL0_FIXTURES,
    )


VARIANTS = (
    Variant(
        "xt09", "XTool legacy", ("xt",), "0.9 (chunk size 0x08000000)",
        Transformation.LOSSLESS, Status.PARTIALLY_IMPLEMENTED,
        (
            ("Framing parser", PASS), ("Literal records", PASS), ("Codec 0 decoder", MISSING),
            ("Codec 1 decoder (Reflate)", PASS), ("Codec 1 data from the official encoder", PASS), ("Codec 1 real container", MISSING),
            ("Bit-exact validation", INCOMPLETE),
        ),
        ("farc",),
        reason="the payload of codec 0 is undocumented in this container; codec 1 is proven on real Reflate data, not on a real container",
        missing_fixtures=("codec 0 records", "a real container with codec 1 (Reflate) records"),
        license_limits="the Reflate encoder ships only as a closed-source Windows DLL; no public tool writes this container",
    ),
    xtl0("xtl0-guid", "XTool XTL0 with GUID", "0.4 to 0.5.3", patched=True),
    xtl0("xtl0-06", "XTool XTL0 without chunk resources", "0.6.1 to 0.6.9", patched=True),
    xtl0("xtl0-07", "XTool XTL0 with 5-bit codec options", "0.7.0 to 0.7.3", patched=True),
    xtl0("xtl0", "XTool XTL0", "0.7.9"),
    Variant(
        "precomp-pcf", "Precomp PCF", ("precomp", "pref"), "0.4.8 (compression method 0)",
        Transformation.LOSSLESS, Status.SYNTHETICALLY_VALIDATED,
        (
            ("Framing parser", PASS), ("DEFLATE records", PASS), ("Bit-exact validation", PASS),
            ("GIF, Base64, bZip2 and MP3 records", MISSING), ("Complete real archive", MISSING),
        ),
        ("farc", "fitunpack-recon"), reason="verified on synthetic files only",
        missing_dependencies=("fitunpack-recon, for the native pipeline",),
        missing_fixtures=("a complete, authorized archive",),
    ),
    Variant(
        "ktsr", "KTSR transform", ("ktsr",), "unknown",
        Transformation.CRYPTOGRAPHIC, Status.UNSUPPORTED,
        (("Framing parser", REFUSED), ("Decoder", REFUSED), ("Bit-exact validation", REFUSED)),
        reason="keyed transformation without a public, authorized implementation",
        missing_dependencies=("an authorized implementation or specification",),
        license_limits="protective purpose not established; keys are never extracted",
    ),
)


def for_method(method):
    name = method.split(":", 1)[0]
    exact = [variant for variant in VARIANTS if name in variant.methods]
    if exact or not families.resolve(method):
        return exact
    # An alias of a known family: describe the variants its payload may have.
    return [variant for variant in VARIANTS if families.resolve(method).family.family_id in variant.families]


def report(variant):
    """Describe one variant as text lines."""
    lines = [
        f"Format: {variant.title}", f"Version: {variant.format_version}",
        f"Class: {variant.transformation}", f"Status: {variant.status}", "",
    ]
    width = max(len(part) for part, _ in variant.parts) + 1
    lines += [f"{part + ':':<{width}}  {state}" for part, state in variant.parts]
    lines += ["", f"Backends: {', '.join(variant.backends) or 'none'}"]
    for label, value in (
        ("Reason", variant.reason),
        ("Missing dependencies", "; ".join(variant.missing_dependencies)),
        ("Missing fixtures", "; ".join(variant.missing_fixtures)),
        ("License limits", variant.license_limits),
    ):
        if value:
            lines.append(f"{label}: {value}")
    lines.append(f"Automatic backend eligibility: {'YES' if variant.automatic else 'NO'}")
    return lines


def codec_report(methods=None):
    """Full report. Without methods, describe the whole registry."""
    from . import reconstruction
    from .backends import assess, find
    from .compatibility import CODECS

    everything = methods is None
    lines = ["CODEC COMPATIBILITY REPORT"]
    for method in dict.fromkeys(CODECS if everything else methods):
        variants = for_method(method)
        for variant in variants:
            lines += ["", *report(variant)]
        added = find(method)
        if added:
            status, detail = assess(added)
            lines += ["", f"Registered decoder for {method}: {status} ({detail})"]
        candidate = families.resolve(method)
        if variants and candidate and method.split(":", 1)[0] not in CODECS:
            lines += ["", f"{method} is not registered. Its name suggests the variants above; "
                      "only the payload can confirm one (--check-compatibility --probe-payload)."]
        if variants:
            continue
        codec = CODECS.get(method.split(":", 1)[0])
        lines += ["", f"Method: {method}"]
        if codec is None:
            lines += [f"Status: {Status.UNKNOWN}", f"Class: {Transformation.UNKNOWN}",
                      "Automatic backend eligibility: NO"]
            continue
        lines += [
            f"Format: {codec.family}", f"Class: {codec.transformation}",
            f"Status: {codec.validation_level}",
            f"Backends: {', '.join(codec.supported_backends) or 'none'}",
        ]
        for label, value in (
            ("Variants", ", ".join(codec.variants)), ("Limits", codec.limits),
            ("Requires", ", ".join(codec.required_capabilities)),
        ):
            if value:
                lines.append(f"{label}: {value}")
        lines.append("Automatic backend eligibility: " + (
            "NO" if codec.experimental or codec.rejected else "YES, subject to the installed helpers"
        ))
    if everything:
        lines += ["", "DEFLATE RECONSTRUCTION BACKENDS"]
        for item in reconstruction.descriptors():
            lines += [
                "", f"Backend: {item.backend_id}", f"Format: {item.format_family}",
                f"Versions: {', '.join(item.supported_versions)}", f"Status: {item.validation_status}",
                f"Encoder: {'yes' if item.encoder_available else 'no'}, "
                f"decoder: {'yes' if item.decoder_available else 'no'}, "
                f"bit-exact: {'yes' if item.bit_exact_supported else 'not established'}",
                f"License: {item.license}", f"Limits: {item.limits}",
            ]
        lines += ["", f"fitunpack-recon: {reconstruction.recon_status()}"]
    return lines
