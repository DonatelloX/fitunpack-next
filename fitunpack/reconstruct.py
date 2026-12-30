"""Installer data reconstruction without running installer commands."""

import ctypes
import ctypes.util
import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .folder_frames import compress_folder
from .verify import _hash_file
from .workers import worker


# Setup identity selects declarative data; installer commands are never interpreted.
PROFILES = {
    "91706091e346dd0ebfa0218f7423f94de73f96c45058b9fc29d4ab890e4fd21a": (
        "new.x5n",
        "MKW.nup",
        "games/MKW.nup",
        (("1", "1.fgr", 9), ("2", "2.fgr", 8)),
    ),
}


def checked_path(root, relative):
    name = str(relative).replace("\\", "/")
    path = Path(name)
    if path.is_absolute() or not path.parts or ":" in name or ".." in path.parts:
        raise ArchiveError(f"unsafe installer path: {name}")
    for part in path.parts:
        root = root / part
        if root.is_symlink():
            raise ArchiveError(f"installer path is a symlink: {root}")
    return root


def existing_path(root, relative):
    """``checked_path``, ignoring letter case where the exact name is absent.

    Installer lists are written for Windows, which treats ``Main.pak`` and
    ``main.pak`` as one file.
    """
    exact = checked_path(root, relative)
    if exact.exists():
        return exact
    current = Path(root)
    for part in exact.relative_to(root).parts:
        step = current / part
        if not step.exists() and current.is_dir():
            matches = [entry for entry in current.iterdir() if entry.name.lower() == part.lower()]
            if len(matches) == 1:
                step = matches[0]
        current = step
        if current.is_symlink():
            raise ArchiveError(f"installer path is a symlink: {current}")
    return current


def manifest_entries(manifest):
    entries = []
    for raw in manifest.read_text(encoding="utf-8-sig").splitlines():
        if not raw.strip() or raw.lstrip().startswith(("#", ";")):
            continue
        fields = raw.strip().split(None, 1)
        if len(fields) != 2 or not re.fullmatch(r"[0-9a-fA-F]{32}", fields[0]):
            raise ArchiveError("invalid installer MD5 manifest")
        # _Redist is one level below the installation root.
        name = fields[1].removeprefix("*").replace("\\", "/").removeprefix("../")
        entries.append((name, fields[0].lower()))
    if not entries or len(dict(entries)) != len(entries):
        raise ArchiveError("empty or duplicate installer manifest entries")
    return dict(entries)


def folder_zstd_dependency():
    """Locate the MKW encoder without rebuilding it during preflight."""
    from .extract import find_tool

    executable = find_tool("FITUNPACK_FOLDER_ZSTD", ["fitunpack-folder-zstd"])
    if executable:
        try:
            version = subprocess.check_output(
                [executable, "--zstd-version"], text=True, timeout=10,
                stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.SubprocessError) as error:
            raise ArchiveError("cannot query the MKW folder compressor version") from error
        if version != "10400":
            raise ArchiveError(f"MKW folder compressor requires Zstandard 1.4.0, found {version}")
        return executable

    library = ctypes.util.find_library("zstd")
    try:
        if library and ctypes.CDLL(library).ZSTD_versionNumber() == 10400:
            return None
    except (OSError, AttributeError):
        pass
    raise ArchiveError(
        "MKW reconstruction requires fitunpack-folder-zstd linked to Zstandard 1.4.0 "
        "(PATH or FITUNPACK_FOLDER_ZSTD)"
    )


def reconstruct(out, work, setup, profile, innoextract, run, log, *, progress=None):
    """Build the final package and return the fully verified installer manifest."""
    from .progress import Progress

    progress = progress or Progress(log, enabled=False)
    diff_name, base_name, final_name, folders = profile
    with TemporaryDirectory(prefix="install-", dir=work) as scratch:
        scratch = Path(scratch)
        run(
            [
                innoextract,
                "--output-dir",
                scratch,
                "--include",
                "app/_Redist/fitgirl.md5",
                "--include",
                "tmp/x7.exe",
                setup,
            ],
            log,
        )
        manifest = manifest_entries(scratch / "app/_Redist/fitgirl.md5")
        expected = manifest.get(final_name)
        if expected is None:
            raise ArchiveError(f"installer manifest missing {final_name}")
        final = checked_path(out, final_name)
        published = {
            name: checked_path(out, name) for name in manifest
            if name != final_name or final.exists()
        }
        total = sum(path.stat().st_size for path in published.values() if path.is_file())
        with progress.stage("final MD5", output_size=total) as stage:
            for name, path in published.items():
                if not path.is_file() or _hash_file(path, "md5", stage.advance) != manifest[name]:
                    raise ArchiveError(f"installer MD5 mismatch: {name}")
        if not final.exists():
            from .extract import find_tool

            hpatchz = find_tool("FITUNPACK_HPATCHZ", ["hpatchz"])
            if not hpatchz:
                raise ArchiveError(
                    "installer reconstruction requires installed hpatchz "
                    "(or FITUNPACK_HPATCHZ)"
                )
            folder_worker = folder_zstd_dependency() or worker("folder_zstd", log)
            inputs = scratch / "inputs"
            inputs.mkdir()
            for folder, name, level in folders:
                log(f"Reconstructing {name} (zstd level {level})")
                with progress.stage(f"compress {name}", children=True):
                    compress_folder(
                        checked_path(out, folder),
                        checked_path(inputs, name),
                        scratch / "tmp/x7.exe",
                        worker_path=folder_worker,
                        level=level,
                    )
            patched = scratch / "patched"
            try:
                run(
                    [
                        hpatchz,
                        "-C-all",
                        inputs,
                        checked_path(out, diff_name),
                        patched,
                    ],
                    log,
                )
            except subprocess.CalledProcessError as error:
                raise ArchiveError(
                    "hpatchz rejected the reconstructed MKW folder frames"
                ) from error
            base = checked_path(out, base_name)
            package = scratch / "assembled"
            # One pass copies the base and a second one reads the result for its MD5.
            with progress.stage("assemble", output_size=2 * base.stat().st_size) as stage:
                assemble(
                    base,
                    patched / (base.name + ".x2d"),
                    patched / (base.name + ".x2m"),
                    package,
                    expected,
                    on_bytes=stage.advance,
                )
            final.parent.mkdir(parents=True, exist_ok=True)
            os.link(package, final)
        log(f"Installer manifest: {len(manifest)}/{len(manifest)} MD5 checks passed")
        return manifest


def assemble(
    base: Path, data: Path, index: Path, output: Path, expected_md5: str, *, on_bytes=None
):
    """Apply an x2n map to a fresh copy and publish only after checksum verification."""
    with index.open("rb") as records, data.open("rb") as payload:
        header = records.read(8)
        if len(header) != 8:
            raise ArchiveError("truncated x2n header")
        size = int.from_bytes(header, "little")
        with base.open("rb") as source, output.open("x+b") as result:
            try:
                if size != base.stat().st_size:
                    raise ArchiveError("unsupported x2n resize")
                while block := source.read(4 << 20):
                    result.write(block)
                    if on_bytes:
                        on_bytes(len(block))
                while record := records.read(8):
                    if len(record) != 8:
                        raise ArchiveError("truncated x2n record")
                    start, length = (
                        int.from_bytes(record[:7], "little"),
                        record[7] or 256,
                    )
                    if start + length > size:
                        raise ArchiveError("x2n write outside output")
                    chunk = payload.read(length)
                    if len(chunk) != length:
                        raise ArchiveError("truncated x2n data")
                    result.seek(start)
                    result.write(chunk)
                if payload.read(1):
                    raise ArchiveError("unused x2n data")
                result.seek(0)
                digest = hashlib.md5()
                while block := result.read(4 << 20):
                    digest.update(block)
                    if on_bytes:
                        on_bytes(len(block))
                if digest.hexdigest() != expected_md5.lower():
                    raise ArchiveError(
                        "reconstructed file does not match installer MD5"
                    )
            except BaseException:
                output.unlink()
                raise
