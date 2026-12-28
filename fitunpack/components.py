"""Static inventory of the files inside an installer and their open replacements.

innoextract unpacks into a temporary directory. No file from the installer is
run or loaded, and no password is tried. A file name never identifies a
component: only a SHA-256 in the registry does.
"""

from __future__ import annotations

import configparser
from dataclasses import asdict, dataclass, field
import fnmatch
from functools import lru_cache
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from . import _native, pe
from .arc import ArchiveError
from .extract import find_tool

MAX_FILE = 256 << 20
MAX_TOTAL = 2 << 30
PROGRAMS = frozenset({".exe", ".dll", ".sys", ".ocx", ".cpl", ".scr", ".com", ".tmp", ".e32", ".bin", ""})
CONFIGURATIONS = frozenset({".ini", ".cfg", ".conf", ".json", ".xml", ".inf", ".reg", ".cmd", ".bat", ".ps1"})
RESOURCES = frozenset({
    ".bmp", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".cur", ".wav", ".mp3", ".ogg", ".mp4", ".avi",
    ".ttf", ".otf", ".txt", ".rtf", ".htm", ".html", ".chm", ".pdf", ".md", ".isl", ".css",
})


@dataclass(frozen=True)
class Component:
    """One registry entry. ``sha256`` is empty for a family without known files."""

    component_id: str
    filename: str
    sha256: str
    product_name: str
    file_version: str
    architecture: str
    upstream_repository: str
    upstream_revision: str
    license: str
    native_linux_available: bool
    native_arm64_available: bool
    compatible_backend: tuple
    supported_format_versions: tuple
    validation_status: str
    family: str = ""
    role: str = "codec"
    note: str = ""
    found_in: tuple = ()


@dataclass
class File:
    """One file of the installer."""

    path: str
    kind: str  # EXECUTABLE, LIBRARY, CONFIGURATION, RESOURCE, UNKNOWN or NOT_INSPECTED
    size: int | None
    sha256: str = ""
    image: pe.Image | None = None
    methods: tuple = ()  # Names that a configuration assigns to this program.
    match: str = "NONE"  # or SHA256, DECLARED_PRODUCT, FILENAME_ONLY
    component: Component | None = None


@dataclass
class Inventory:
    installer: str
    sha256: str
    setup_version: str
    files: list = field(default_factory=list)
    aliases: dict = field(default_factory=dict)  # Method name -> command, as written.
    warnings: list = field(default_factory=list)


@lru_cache(maxsize=1)
def registry():
    return json.loads(Path(_native.__file__).with_name("components.json").read_text(encoding="utf-8"))


def _component(family, details, item=None):
    item = item or {}
    digest = item.get("sha256", "")
    return Component(
        component_id=f"{family}:{digest[:12]}" if digest else family,
        filename=item.get("filename", ""), sha256=digest,
        product_name=item.get("product_name") or details["title"],
        file_version=item.get("file_version", ""), architecture=item.get("architecture", ""),
        upstream_repository=details["upstream_repository"],
        upstream_revision=item.get("upstream_revision", ""), license=details["license"],
        native_linux_available=details["native_linux_available"],
        native_arm64_available=details["native_arm64_available"],
        compatible_backend=tuple(details["compatible_backend"]),
        supported_format_versions=tuple(details["supported_format_versions"]),
        validation_status=details["validation_status"], family=family, role=details["role"],
        note=details["note"],
        found_in=tuple(source["release"] for source in item.get("found_in", ())),
    )


def components():
    """Every known file as a flat record."""
    families = registry()["families"]
    return [_component(item["family"], families[item["family"]], item) for item in registry()["files"]]


@lru_cache(maxsize=1)
def _by_digest():
    return {component.sha256: component for component in components()}


def identify(name, digest, image=None):
    """Return the strength of the evidence and the component it points to."""
    exact = _by_digest().get(digest)
    if exact:
        return "SHA256", exact
    product = image.strings.get("ProductName", "").strip().lower() if image else ""
    named = None
    for family, details in registry()["families"].items():
        if product and product in details["product_names"]:
            return "DECLARED_PRODUCT", _component(family, details)
        if named is None and any(fnmatch.fnmatch(name.lower(), item) for item in details["filenames"]):
            named = family, details
    # The name of a script or text file says nothing about a program.
    return ("FILENAME_ONLY", _component(*named)) if named and image else ("NONE", None)


def setup_version(path):
    """Version text of the Inno Setup data, read from the file itself."""
    pattern = re.compile(rb"(?:My )?Inno Setup Setup Data \([^)\0]{1,32}\)(?: \(u\))?")
    tail = b""
    with open(path, "rb") as stream:
        while chunk := stream.read(1 << 20):
            found = pattern.search(tail + chunk)
            if found:
                return found.group().decode("ascii", "replace")
            tail = chunk[-128:]
    return ""


def _innoextract(*arguments, timeout=3600):
    tool = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
    if not tool:
        raise ArchiveError("missing dependency (innoextract)")
    try:
        result = subprocess.run(
            [tool, "--color=0", "--progress=0", "--no-warn-unused", *map(str, arguments)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ArchiveError(f"innoextract: {error}") from error
    return (
        result.returncode, result.stdout.decode("utf-8", "replace"),
        result.stderr.decode("utf-8", "replace"),
    )


UNITS = {"B": 1, "KiB": 1 << 10, "MiB": 1 << 20, "GiB": 1 << 30, "TiB": 1 << 40}
LISTED = re.compile(r'^ - "(?P<path>.+?)"(?P<notes>(?: \[[^]]*\])*) \((?P<size>[\d.]+) (?P<unit>[KMGT]?i?B)\)')


def _listing(setup):
    """Return the files as (path, rounded size)."""
    code, output, errors = _innoextract("--list", "--list-sizes", setup)
    found = {}
    for line in output.splitlines():
        match = LISTED.match(line)
        if match:
            # Sizes are rounded for display: they only bound the extraction.
            found[match["path"]] = int(float(match["size"]) * UNITS.get(match["unit"], 1))
    if code or not found:
        reason = next((line.strip() for line in errors.splitlines() if line.strip()), "no files listed")
        version = setup_version(setup) or "no Inno Setup data found"
        if "Unexpected setup data version" in errors:
            reason = "this format is newer than the installed innoextract supports"
        raise ArchiveError(f"{Path(setup).name}: innoextract cannot read it ({version}): {reason}")
    return found, [line.strip() for line in errors.splitlines() if line.strip()]


def _kind(path, data):
    suffix = PurePosixPath(path.lower()).suffix
    if pe.is_mz(data):
        return "EXECUTABLE"
    if suffix in CONFIGURATIONS:
        return "CONFIGURATION"
    return "RESOURCE" if suffix in RESOURCES else "UNKNOWN"


def method_commands(text):
    """Method names that a FreeArc ``arc.ini`` assigns to external programs.

    The commands are only split, never run. One section can name several methods.
    """
    config = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True)
    try:
        config.read_string(text)
    except configparser.Error:
        return {}
    found = {}
    for section in config.sections():
        kind, _, names = section.partition(":")
        if kind.strip().lower() != "external compressor":
            continue
        command = config.get(section, "unpackcmd", fallback="") or ""
        for name in filter(None, map(str.strip, names.split(","))):
            found[name] = command.strip()
    return found


def program_of(command):
    """Base name of the program in a Windows command line, in lower case."""
    try:
        words = shlex.split(command, posix=False)
    except ValueError:
        return ""
    return PureWindowsPath(words[0].strip('"')).name.lower() if words else ""


def _decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8-sig", "replace")


def inspect_installer(setup, *, max_file=MAX_FILE, max_total=MAX_TOTAL):
    """Describe every file of an Inno Setup installer without running anything."""
    setup = Path(setup)
    digest = hashlib.sha256()
    with setup.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    listed, warnings = _listing(setup)
    result = Inventory(str(setup), digest.hexdigest(), setup_version(setup), warnings=warnings)
    chosen, total = set(), 0

    def rank(path):
        suffix = PurePosixPath(path.lower()).suffix
        return 0 if suffix in PROGRAMS else 1 if suffix in CONFIGURATIONS else 2

    for path in sorted(listed, key=lambda path: (rank(path), listed[path])):
        if listed[path] <= max_file and total + listed[path] <= max_total:
            chosen.add(path)
            total += listed[path]
    with TemporaryDirectory(prefix="fitunpack-components-") as directory:
        includes = []
        if len(chosen) < len(listed):
            includes = [word for path in sorted(chosen) for word in ("--include", path)]
        if chosen:
            code, _, errors = _innoextract(
                "--silent", "--extract", "--timestamps", "none", "--output-dir", directory, *includes, setup,
            )
            if code:
                reason = next((line.strip() for line in errors.splitlines() if line.strip()), f"exit {code}")
                raise ArchiveError(f"{setup.name}: innoextract failed: {reason}")
        root = Path(directory)
        for path in sorted(listed, key=str.lower):
            source = root / path
            if path not in chosen or source.is_symlink() or not source.is_file():
                result.files.append(File(path, "NOT_INSPECTED", None))
                continue
            data = source.read_bytes()
            item = File(path, _kind(path, data), len(data), hashlib.sha256(data).hexdigest())
            if item.kind == "EXECUTABLE":
                try:
                    item.image = pe.parse(data)
                    item.kind = "LIBRARY" if item.image.is_dll else "EXECUTABLE"
                except pe.PEError:
                    item.kind = "UNKNOWN"
            elif item.kind == "CONFIGURATION" and path.lower().endswith(".ini"):
                result.aliases.update(method_commands(_decode(data)))
            item.match, item.component = identify(PurePosixPath(path).name, item.sha256, item.image)
            result.files.append(item)
    for item in result.files:
        name = PurePosixPath(item.path).name.lower()
        item.methods = tuple(sorted(
            alias for alias, command in result.aliases.items() if program_of(command) == name
        ))
    missing = [item.path for item in result.files if item.kind == "NOT_INSPECTED"]
    if missing:
        result.warnings.append(f"{len(missing)} files exceed the inspection limits")
    return result


def backends():
    """Every decoder program, whether it is installed and where it was validated."""
    from . import freearc, reconstruction
    from .compatibility import find_farc

    result = []
    for item in registry()["backends"]:
        tool = find_tool(item["env"], [item["tool"]])
        path = str(tool) if tool and Path(tool).is_file() else None
        state, detail = ("AVAILABLE", path) if path else ("NOT_INSTALLED", "")
        if path and item["id"] == "farc" and not find_farc(pinned=True):
            state, detail = "UNPINNED", "only with an explicit --farc"
        check = {"fitunpack-recon": reconstruction.connect, "fitunpack-freearc": freearc.connect}.get(item["id"])
        if path and check:
            try:
                check()
            except ArchiveError as error:
                state, detail = "INCOMPATIBLE", str(error)
        result.append({**item, "path": path, "state": state, "detail": detail})
    return sorted(result, key=lambda item: (item["order"], item["id"]))


def declared_version(image):
    """The version a file claims. Many tools leave the binary field at zero."""
    binary = image.file_version if image.file_version.strip("0.") else ""
    text = image.strings.get("FileVersion", "")
    return binary or (text if text.strip("0., ") else "")


def decision(item, programs):
    """What fitunpack would do about one identified file."""
    component = item.component
    usable = [
        name for name in component.compatible_backend
        if name.startswith("native:")
        or programs.get(name.split(":")[0], {}).get("state") in {"AVAILABLE", "UNPINNED"}
    ]
    return {
        "open_source_implementation": "FOUND" if component.upstream_repository or any(
            not name.startswith("native:") for name in component.compatible_backend
        ) else "NOT_FOUND",
        "native_linux_backend": "AVAILABLE" if usable else (
            "NOT_INSTALLED" if component.compatible_backend else "NONE"
        ),
        "usable_backends": usable,
        # The evidence belongs to the format family, so it applies to a known file only.
        "binary_compatibility": component.validation_status if item.match == "SHA256" else "NOT_VALIDATED",
        # Methods are selected from the archive, never from a file in the installer.
        "automatic_selection": "DISABLED",
    }


def as_dict(inventory):
    """JSON form of the inventory, with the decisions."""
    programs = {item["id"]: item for item in backends()}
    entries = []
    for item in inventory.files:
        entry = asdict(item)
        if item.component:
            entry["decision"] = decision(item, programs)
        entries.append(entry)
    return {
        "installer": Path(inventory.installer).name, "sha256": inventory.sha256,
        "setup_version": inventory.setup_version, "warnings": inventory.warnings,
        "method_commands": inventory.aliases, "files": entries,
    }


def inventory_lines(inventory):
    """Text of ``--inspect-installer``."""
    lines = [
        "INSTALLER INVENTORY", "", f"Installer: {Path(inventory.installer).name}",
        f"SHA-256: {inventory.sha256}", f"Format: {inventory.setup_version or 'unknown'}",
    ]
    lines += [f"Warning: {text}" for text in inventory.warnings]
    for kind in ("EXECUTABLE", "LIBRARY", "CONFIGURATION", "UNKNOWN", "RESOURCE", "NOT_INSPECTED"):
        chosen = [item for item in inventory.files if item.kind == kind]
        if not chosen:
            continue
        lines += ["", f"{kind} ({len(chosen)})"]
        for item in chosen:
            lines.append(f"  {item.path}" + (f"  {item.size} bytes" if item.size is not None else ""))
            if item.sha256 and kind != "RESOURCE":
                lines.append(f"    SHA-256: {item.sha256}")
            image = item.image
            if not image:
                continue
            lines.append(f"    Format: {image.format} {image.architecture}")
            for label, value in (
                ("Version", declared_version(image)),
                ("Product", image.strings.get("ProductName")),
                ("Description", image.strings.get("FileDescription")),
                ("Company", image.strings.get("CompanyName")),
                ("Copyright", image.strings.get("LegalCopyright")),
                ("Imports", ", ".join(image.imports)),
                ("Signature", image.signature),
            ):
                if value:
                    lines.append(f"    {label}: {value}")
    if inventory.aliases:
        lines += ["", "METHODS OF EXTERNAL PROGRAMS"]
        lines += [f"  {name}: {command}" for name, command in sorted(inventory.aliases.items())]
    return lines


def component_lines(inventory):
    """Text of ``--component-report``."""
    from .compatibility import CODECS

    programs = {item["id"]: item for item in backends()}
    lines = ["INSTALLER COMPONENT REPORT"]
    unknown = []
    for item in inventory.files:
        if item.image and not item.component:
            unknown.append(item)
        if not item.component:
            continue
        component, verdict = item.component, decision(item, programs)
        version = component.file_version if item.match == "SHA256" else ""
        declared = declared_version(item.image) if item.image else ""
        lines += [
            "", f"Component: {item.path}", f"Identity: {component.product_name}"
            + (" (SHA256)" if item.match == "SHA256" else f", candidate only ({item.match})"),
            "Version: " + (
                version or (f"{declared} (declared by the file)" if declared else "not identified")
            ),
            f"Architecture: {item.image.architecture if item.image else 'none'}",
            f"Upstream: {component.upstream_repository or 'none public'}"
            + (f" at {component.upstream_revision}" if component.upstream_revision else ""),
            f"License: {component.license}",
            f"Open-source implementation: {verdict['open_source_implementation']}",
            f"Native Linux backend: {verdict['native_linux_backend']}"
            + (f" ({', '.join(component.compatible_backend)})" if component.compatible_backend else ""),
            f"Native ARM64 implementation: {'YES' if component.native_arm64_available else 'NO'}",
            f"Binary compatibility: {verdict['binary_compatibility']}",
            f"Automatic selection: {verdict['automatic_selection']}",
        ]
        if component.supported_format_versions:
            lines.append(f"Formats: {', '.join(component.supported_format_versions)}")
        for method in item.methods:
            codec = CODECS.get(method.split(":", 1)[0])
            lines.append(f"Method {method}: {codec.validation_level if codec else 'UNKNOWN'}")
        if component.note:
            lines.append(f"Note: {component.note}")
    if len(lines) == 1:
        lines += ["", "No known component was found."]
    if unknown:
        lines += ["", "Programs without a known identity:"]
        for item in unknown:
            methods = f", methods: {', '.join(item.methods)}" if item.methods else ""
            lines.append(f"  {item.path} ({item.image.architecture}{methods})")
    return lines


def backend_lines():
    """Text of ``--backend-report``."""
    lines = ["BACKEND REPORT", "", f"Platform: {platform.system()} {platform.machine()}"]
    for item in backends():
        lines += [
            "", f"Backend: {item['id']}",
            f"State: {item['state']}" + (f" ({item['detail']})" if item["detail"] else ""),
            f"Source: {item['repository']}" + (f" at {item['revision']}" if item["revision"] else ""),
            f"License: {item['license']}", f"Language: {item['language']}",
            f"Linux x86-64: {item['linux_x86_64']}", f"Linux ARM64: {item['linux_arm64']}",
            f"Streaming: {'yes' if item['streaming'] else 'no'}",
            "Component families: " + (", ".join(
                name for name, details in registry()["families"].items()
                if any(backend.split(":")[0] == item["id"] for backend in details["compatible_backend"])
            ) or "none"),
        ]
    return lines


def write_json(data, target):
    """Write a report to a new file, or to standard output for ``-``."""
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if str(target) == "-":
        print(text, end="")
        return
    with open(target, "x", encoding="utf-8") as stream:
        stream.write(text)
