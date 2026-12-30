"""Installer-independent planning and validation of final output."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import innerpack, litpatch, rtpatch, vcdiff_resources
from . import language as languages
from .arc import ArchiveError
from .extract import find_tool
from .recompress import RECOMPRESSORS, recompress
from .reconstruct import PROFILES, assemble, checked_path, existing_path, manifest_entries, reconstruct
from .resource_map import assemble_resources, read_literal_patch, read_resource_map
from .progress import Progress
from .verify import _hash_file
from .workspace import WORK_NAME

ODYSSEY_SETUP = "1866bac0128c85d0781679f24e21e121b073a18e5fe82e3729a962835e705420"
ODYSSEY_STEM = "9901451ef4a8f3c71ea9dc2cc5995769"
ODYSSEY_RESULT = f"user/nand/user/Contents/registered/{ODYSSEY_STEM}.nca"


@dataclass(frozen=True)
class Operation:
    name: str
    input_format: str
    output_format: str
    dependencies: tuple
    version: str
    limits: str
    validation: str
    status: str


OPERATIONS = {
    "inner_pack": Operation(
        "inner pack reconstruction", "Ogg pack and HDiffPatch", "installer files",
        ("innoextract", "hpatchz"), "Vorbis Ogg pack",
        "stored FreeArc result", "installer MD5", "SUPPORTED_WITH_PROFILE",
    ),
    "mkw": Operation(
        "MKW reconstruction", "folder frames and HDiffPatch", "MKW.nup",
        ("innoextract", "hpatchz", "Zstandard 1.4.0 folder worker"), "pinned setup",
        "profile-defined folder frames", "installer MD5", "SUPPORTED_WITH_PROFILE",
    ),
    "vcdiff_resources": Operation(
        "VCDIFF resource reconstruction", "VCDIFF, resource map and FGU data", "NCA bytes",
        ("innoextract", "xdelta3", "native Yaz0 worker"), "resource recipe",
        "8 GiB output, 2 MiB metadata", "Mario Kart 8 Deluxe installer MD5", "SUPPORTED_WITH_PROFILE",
    ),
    "x2n_vcdiff": Operation(
        "VCDIFF x2n reconstruction", "VCDIFF and x2n map", "patched resource file",
        ("xdelta3",), "x2n map with a VCDIFF payload", "same-size output",
        "installer MD5", "SUPPORTED_WITH_PROFILE",
    ),
    "resource_map": Operation(
        "Odyssey resource reconstruction", "resource map, literal gap data, x2 and resources",
        "opaque NCA bytes", ("innoextract", "native Yaz0 worker"),
        "pinned setup, x2 literal records", "8 GiB output, 2 MiB metadata",
        "installer MD5", "SUPPORTED_WITH_PROFILE",
    ),
    "literal_patch": Operation(
        "installer patches", "RTPatch package and x2 literal records", "extracted files",
        ("innoextract", "native 32-bit worker"), "pinned patchw32.dll, x2 records",
        "one copy of the patched files",
        "installer or repack MD5", "SUPPORTED_WITH_PROFILE",
    ),
}


def x2n_inputs(name):
    leaf = Path(name).name
    return f"{Path(leaf).stem}.fgpack", f"{leaf}.x2d.x", f"{leaf}.x2m"


def existing_x2n_output(out, relative, setup, tool):
    """Recognize a published x2n result without trusting modified archive bytes."""
    if not setup or not tool or not all(checked_path(out, name).is_file() for name in x2n_inputs(relative)):
        return False
    expected = load_final_manifest(setup, tool).get(relative)
    return bool(expected and _hash_file(checked_path(out, relative), "md5") == expected)


def apply_x2n_vcdiff(out, relative, expected, log, *, progress):
    from .process import run_active

    tool = find_tool("FITUNPACK_XDELTA3", ["xdelta3"])
    if not tool:
        raise ArchiveError("missing resource reconstruction dependency: xdelta3")
    base = checked_path(out, relative)
    pack, patch, index = (checked_path(out, name) for name in x2n_inputs(relative))
    with TemporaryDirectory(prefix=".fitunpack-x2n-", dir=base.parent) as directory:
        data, staged = (Path(directory) / name for name in ("data", "assembled"))
        log(f"  applying VCDIFF to {pack.name}")
        run_active([tool, "-D", "-R", "-d", "-s", pack, patch, data], timeout=600)
        with progress.stage("apply x2n", output_size=2 * base.stat().st_size) as stage:
            assemble(base, data, index, staged, expected, on_bytes=stage.advance)
        os.replace(staged, base)

def postprocess_plan(setup_id, paths):
    if setup_id in PROFILES:
        return OPERATIONS["mkw"]
    paths = {str(path).lower() for path in paths}
    if setup_id == ODYSSEY_SETUP and f"{ODYSSEY_STEM}.nca.map" in paths:
        return OPERATIONS["resource_map"]
    if {innerpack.PACK, innerpack.PATCH} <= paths:
        return OPERATIONS["inner_pack"]
    if any(
        path.endswith(".x2m") and set(x2n_inputs(path[:-4])) <= paths
        for path in paths
    ):
        return OPERATIONS["x2n_vcdiff"]
    if vcdiff_resources.matches(paths):
        return OPERATIONS["vcdiff_resources"]
    if any(path.endswith((".nca.map", ".nca.sml", ".x5n")) for path in paths):
        return Operation(
            "unrecognized installer reconstruction", "installer intermediates",
            "unknown", (), "unknown", "unknown", "unknown", "UNSUPPORTED",
        )
    if litpatch.targets(paths) or any(path.rsplit("/", 1)[-1] == "patch.pak" for path in paths):
        return OPERATIONS["literal_patch"]
    return None


# Observed sizes of the pinned Odyssey profile: final NCA and cached Yaz0 fragments.
ODYSSEY_OUTPUT_BYTES = 6_203_061_760
ODYSSEY_CACHE_BYTES = 4_592_236_858


def reconstruction_space(out, setup_id, infos):
    """Bytes of final output and of scratch that reconstruction still needs."""
    sizes = {
        entry.path: entry.size for info in infos for block in info.blocks for entry in block.files
    }
    operation = postprocess_plan(setup_id, sizes)
    if operation is OPERATIONS["mkw"]:
        diff, base, final, folders = PROFILES[setup_id]
        if (out / final).exists():
            return 0, 0
        prefixes = tuple(f"{folder}/" for folder, _, _ in folders)
        frames = sum(size for path, size in sizes.items() if path.startswith(prefixes))
        return sizes.get(base, 0), 2 * frames + sizes.get(diff, 0)
    if operation is OPERATIONS["inner_pack"]:
        return innerpack.space(
            next(size for path, size in sizes.items() if path.lower() == innerpack.PACK)
        )
    if operation is OPERATIONS["x2n_vcdiff"]:
        names = {path.lower(): size for path, size in sizes.items()}
        for name in names:
            pack, patch, index = x2n_inputs(name)
            if {pack, patch, index} <= names.keys():
                return names[name], names[pack] + names[patch]
    if operation is OPERATIONS["vcdiff_resources"]:
        # Bound the target, patched gap stream and worst-case Yaz0 size.
        gaps = max((size for path, size in sizes.items() if path.lower().endswith(".nca.sml")), default=0)
        decoded = sum(size for path, size in sizes.items() if path.lower().startswith("temp/") and path.lower().endswith(".fgu"))
        return vcdiff_resources.MAX_OUTPUT, gaps + decoded + (decoded + 7) // 8
    if operation is OPERATIONS["resource_map"]:
        if (out / ODYSSEY_RESULT).exists():
            return 0, 0
        return ODYSSEY_OUTPUT_BYTES, ODYSSEY_CACHE_BYTES
    if operation is OPERATIONS["literal_patch"]:
        names = {path.lower(): size for path, size in sizes.items()}
        literal = max((names[name.lower()] for name in litpatch.targets(sizes)), default=0)
        # RTPatch keeps a patched copy of every file in the package's folder.
        folders = {name.rpartition("/")[0] for name in names if name.rsplit("/", 1)[-1] == "patch.pak"}
        staged = sum(
            size for name, size in names.items()
            if name.rpartition("/")[0] in folders and name.endswith(".pak")
        )
        return 0, max(literal, staged)
    return 0, 0


def reconstruction_inputs(setup_id, paths):
    """Select the archive files that only serve a supported reconstruction."""
    paths = list(paths)
    operation = postprocess_plan(setup_id, paths)
    if operation is OPERATIONS["mkw"]:
        diff, base, _, folders = PROFILES[setup_id]
        prefixes = tuple(f"{folder}/" for folder, _, _ in folders)
        return {path for path in paths if path in (diff, base) or path.startswith(prefixes)}
    if operation is OPERATIONS["resource_map"]:
        return {path for path in paths if is_intermediate(path)}
    if operation is OPERATIONS["inner_pack"]:
        return {path for path in paths if path.lower() in (innerpack.PACK, innerpack.PATCH)}
    if operation is OPERATIONS["literal_patch"]:
        return {name + litpatch.SUFFIX for name in litpatch.targets(paths)} | {
            path for path in paths if path.lower().rsplit("/", 1)[-1] == "patch.pak"
        }
    return set()


def load_final_manifest(setup, tool):
    with TemporaryDirectory(prefix="fitunpack-manifest-") as directory:
        subprocess.run(
            [
                tool, "--silent", "--output-dir", directory,
                "--include", "app/_Redist/fitgirl.md5", str(setup),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300,
        )
        manifest = Path(directory) / "app/_Redist/fitgirl.md5"
        return manifest_entries(manifest) if manifest.is_file() else {}


@dataclass(frozen=True)
class ManifestReport:
    expected: int
    missing: tuple
    invalid: tuple
    intermediates: tuple
    extra: tuple

    @property
    def verified(self):
        return not self.missing and not self.invalid


def is_intermediate(path):
    name = str(path).lower()
    return name in (innerpack.PACK, innerpack.PATCH) or name.endswith(
        (".nca.map", ".nca.sml", ".x2", ".x5n")
    ) or (
        name.startswith("temp/") and name.endswith((".fgu", ".szs", ".bfstm", ".aras", ".mp4"))
    )


def verify_final_manifest(out, manifest, *, inventory=False, progress=None):
    progress = progress or Progress(enabled=False)
    missing, invalid = [], []
    paths = {name: existing_path(out, name) for name in manifest}
    total = sum(path.stat().st_size for path in paths.values() if path.is_file())
    with progress.stage("final MD5", output_size=total) as stage:
        for name, expected in manifest.items():
            path = paths[name]
            if not path.is_file():
                missing.append(name)
            elif _hash_file(path, "md5", stage.advance) != expected:
                invalid.append(name)
    intermediates, extra = [], []
    listed = {path.relative_to(out).as_posix() for path in paths.values()}
    if inventory and out.is_dir():
        for path in sorted(out.rglob("*")):
            name = path.relative_to(out).as_posix()
            if name.startswith(WORK_NAME + "/") or not path.is_file() or name in listed:
                continue
            (intermediates if is_intermediate(name) else extra).append(name)
    return ManifestReport(len(manifest), tuple(missing), tuple(invalid), tuple(intermediates), tuple(extra))


def report_manifest(report, log, *, inventory=False):
    for name in report.missing:
        log(f"  missing {name}")
    for name in report.invalid:
        log(f"  checksum mismatch {name}")
    if inventory:
        log(f"  intermediates: {len(report.intermediates)}; extra files: {len(report.extra)}")
        for name in report.intermediates:
            if not name.startswith("temp/"):
                log(f"  intermediate {name}")
        for name in report.extra:
            log(f"  extra {name}")
    if report.missing:
        log(f"FINAL_OUTPUT_INCOMPLETE {len(report.missing)} missing")
    if report.invalid:
        log(f"FINAL_OUTPUT_CORRUPTED {len(report.invalid)} checksum mismatches")
    if report.verified:
        log(f"FINAL_OUTPUT_VERIFIED {report.expected} installer MD5 checks")


def _restore_yaz0_fragments(out, sources, log, on_bytes=None):
    profile_name = "yaz0-level1"
    profile = RECOMPRESSORS[profile_name]
    cache = checked_path(out, ".fitunpack-native/odyssey-yaz0-v1")
    cache.mkdir(parents=True, mode=0o700, exist_ok=True)

    def convert(source):
        stat = source.stat()
        key = hashlib.sha256(
            f"{profile.version}:{source}:{stat.st_size}:{stat.st_mtime_ns}".encode()
        ).hexdigest()
        target = cache / f"{key}.szs"
        if target.is_symlink():
            raise ArchiveError(f"unsafe cached resource path: {target}")
        if not target.is_file():
            recompress(profile_name, source, target, log=log)
        return source, target

    workers = min(4, os.cpu_count() or 1)
    log(f"  restoring {len(sources)} Yaz0 resources with up to {workers} workers")
    # Compile before starting workers so independent resources share a single build.
    from .workers import worker

    worker(profile.worker_name, log)
    outputs = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(convert, source) for source in sorted(sources)]
        try:
            for index, future in enumerate(as_completed(futures), 1):
                source, target = future.result()
                outputs[source] = target
                if on_bytes:
                    on_bytes(target.stat().st_size)
                if index % 100 == 0:
                    log(f"  Yaz0 resources ready: {index}/{len(sources)}")
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return outputs


def rebuild_odyssey(out, expected, log, on_bytes=None):
    mapping = read_resource_map(checked_path(out, f"{ODYSSEY_STEM}.nca.map"))
    size, patches = read_literal_patch(checked_path(out, f"{ODYSSEY_STEM}.x2"))
    if patches:
        szs_offsets = {item.offset for item in mapping if item.path.endswith(".szs")}
        remaining_headers = set(szs_offsets)
        for offset, literal in patches:
            start = offset - 10 if offset - 10 in szs_offsets else offset - 11
            if len(literal) != 1 or start not in remaining_headers:
                raise ArchiveError("Odyssey x2 record does not match a Yaz0 header")
            remaining_headers.remove(start)
        if remaining_headers:
            raise ArchiveError("Odyssey x2 stream is missing Yaz0 header corrections")
    gaps_path = checked_path(out, f"{ODYSSEY_STEM}.nca.sml")
    target = checked_path(out, ODYSSEY_RESULT)
    if target.exists():
        raise ArchiveError(f"refusing to overwrite existing file: {target}")
    if shutil.disk_usage(out).free < size:
        raise ArchiveError(f"resource output needs at least {size} free bytes")

    paths = {item.path: checked_path(out, item.path) for item in mapping}
    missing = {name for name, path in paths.items() if not path.is_file()}
    candidates = {
        name: checked_path(out, str(Path(name).with_suffix(".fgu")))
        for name in missing if name.endswith(".szs")
    }
    sources = {name: path for name, path in candidates.items() if path.is_file()}
    if missing:
        if sources.keys() != missing or RECOMPRESSORS["yaz0-level1"].status != "SUPPORTED_WITH_PROFILE":
            raise ArchiveError(
                f"POSTPROCESS_UNSUPPORTED {len(missing)} distinct mapped resources missing; "
                f"{len(sources)} require exact FGU to Yaz0 recompression"
            )
        encoded = _restore_yaz0_fragments(out, set(sources.values()), log, on_bytes)
        paths.update({name: encoded[source] for name, source in sources.items()})
    resources = []
    for item in mapping:
        path = paths[item.path]
        resources.append((item.offset, path, path.stat().st_size, 0))

    if sum(length for _, _, length, _ in resources) + gaps_path.stat().st_size != size:
        raise ArchiveError("resource lengths and gap data disagree with the x2 output size")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, prefix=".fitunpack-resource-", delete=False) as output:
        staged = Path(output.name)
        try:
            log(f"  assembling {len(resources)} resource spans, {size} bytes")
            with gaps_path.open("rb") as gaps:
                assembled = 0

                def report(written):
                    nonlocal assembled
                    log(f"  resource assembly: {written}/{size} bytes")
                    if on_bytes:
                        on_bytes(written - assembled)
                    assembled = written

                assemble_resources(output, gaps, resources, size, patches, progress=report)
            output.close()
            log("  verifying reconstructed NCA against installer MD5")
            if _hash_file(staged, "md5") != expected:
                log("FINAL_OUTPUT_CORRUPTED reconstructed NCA differs from installer MD5")
                raise ArchiveError("reconstructed resource output does not match installer MD5")
            os.link(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    log("POSTPROCESS_COMPLETED Odyssey resource reconstruction")


def finish_postprocessing(out, setup, setup_id, paths, run, log, *, progress=None, language=None):
    """Reconstruct and verify. Return the installer manifest only if it was verified."""
    progress = progress or Progress(log, enabled=False)
    paths = list(paths)
    operation = postprocess_plan(setup_id, paths)
    tool = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
    if operation:
        log(f"POSTPROCESS_REQUIRED {operation.name}")
    try:
        if operation is OPERATIONS["mkw"]:
            if not tool:
                raise ArchiveError("POSTPROCESS_UNSUPPORTED missing innoextract")
            work = checked_path(out, ".fitunpack-native")
            work.mkdir(mode=0o700, exist_ok=True)
            manifest = reconstruct(
                out, work, setup, PROFILES[setup_id], tool, run, log, progress=progress
            )
            log("POSTPROCESS_COMPLETED MKW reconstruction")
            log("FINAL_OUTPUT_VERIFIED installer MD5")
            return manifest

        try:
            manifest = load_final_manifest(setup, tool) if setup and tool else {}
        except (OSError, subprocess.SubprocessError) as error:
            if operation:
                raise ArchiveError("POSTPROCESS_UNSUPPORTED installer manifest unavailable") from error
            manifest = {}
        if operation is OPERATIONS["literal_patch"]:
            names = litpatch.targets(paths)
            accepted = litpatch.shipped_checksums(out, paths, language)
            for name, digest in manifest.items():
                accepted[name.lower()] = {digest}
            # The known repack's Russian installation is the unpatched game.
            packages = [] if language == "rus" else rtpatch.packages(out, paths)
            for package in packages:
                with progress.stage("RTPatch"):
                    rtpatch.apply(out, package, accepted, setup, tool, log)
            with progress.stage("x2 patches") as stage:
                litpatch.apply(out, names, accepted, log, on_bytes=stage.advance)
            if names or packages:
                log("POSTPROCESS_COMPLETED installer patches")
            operation = None
        if manifest:
            report = verify_final_manifest(out, manifest, progress=progress)
            if report.verified:
                if operation:
                    log(f"POSTPROCESS_COMPLETED {operation.name} (existing output verified)")
                report_manifest(report, log)
                return manifest
            if operation is OPERATIONS["inner_pack"] and report.missing and not report.invalid:
                try:
                    with progress.stage("inner pack") as stage:
                        innerpack.rebuild(
                            out, manifest, report.missing, run, log, on_bytes=stage.advance
                        )
                except (ArchiveError, OSError):
                    report_manifest(report, log)
                    raise
                log("POSTPROCESS_COMPLETED inner pack reconstruction")
                log(f"FINAL_OUTPUT_VERIFIED {len(manifest)} installer MD5 checks")
                return manifest
            if operation is OPERATIONS["x2n_vcdiff"] and len(report.invalid) == 1 and not report.missing:
                relative = report.invalid[0]
                if all(checked_path(out, name).is_file() for name in x2n_inputs(relative)):
                    apply_x2n_vcdiff(out, relative, manifest[relative], log, progress=progress)
                    log("POSTPROCESS_COMPLETED VCDIFF x2n reconstruction")
                    log(f"FINAL_OUTPUT_VERIFIED {len(manifest)} installer MD5 checks")
                    return manifest
            if operation is OPERATIONS["vcdiff_resources"] and len(report.missing) == 1 and not report.invalid:
                relative = report.missing[0]
                recipe = vcdiff_resources.read_recipe(checked_path(out, vcdiff_resources.RECIPE))
                if Path(relative).name.lower() == recipe.result:
                    vcdiff_resources.rebuild(out, setup, tool, recipe, relative, manifest[relative], log)
                    log("POSTPROCESS_COMPLETED VCDIFF resource reconstruction")
                    log(f"FINAL_OUTPUT_VERIFIED {len(manifest)} installer MD5 checks")
                    return manifest
            if operation is OPERATIONS["resource_map"] and report.missing == (ODYSSEY_RESULT,) and not report.invalid:
                try:
                    with progress.stage(
                        "Odyssey reconstruction",
                        output_size=ODYSSEY_OUTPUT_BYTES + ODYSSEY_CACHE_BYTES,
                    ) as stage:
                        rebuild_odyssey(out, manifest[ODYSSEY_RESULT], log, stage.advance)
                except (ArchiveError, OSError):
                    report_manifest(report, log)
                    raise
                log(f"FINAL_OUTPUT_VERIFIED {len(manifest)} installer MD5 checks")
                return manifest
            report_manifest(report, log)

        if operation:
            raise ArchiveError(f"POSTPROCESS_UNSUPPORTED {operation.name}")
        if manifest:
            raise ArchiveError("installer manifest verification failed")
        if language:
            manifest = languages.install(out, language, log)
            report = verify_final_manifest(out, manifest, progress=progress)
            report_manifest(report, log)
            if not report.verified:
                raise ArchiveError(f"the {language} installation does not match its MD5 list")
            return manifest
        log("FINAL_OUTPUT_UNVERIFIED installer manifest unavailable")
        return None
    except (ArchiveError, OSError, ValueError, subprocess.SubprocessError):
        log("FINAL_OUTPUT_UNVERIFIED")
        raise
