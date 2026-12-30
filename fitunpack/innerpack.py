"""Rebuild the files that an installer stores as ``inner.fgpack``.

The installer converts the Ogg streams of ``inner.fgpack`` back into FSB5 data with
its ``fsb.exe``, then applies the HDiffPatch file ``inner.fgpack.x5``. The result is
a stored FreeArc archive holding the final files. ``oggfsb`` does the conversion
natively: no program from the installer is run.
"""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .arc import ArchiveError, extract_solid, inspect_archive
from .extract import find_tool
from .oggfsb import convert
from .reconstruct import checked_path
from .verify import _hash_file
from .workspace import WORK_NAME

PACK = "inner.fgpack"
PATCH = "inner.fgpack.x5"


def missing_tools():
    """Name the programs the reconstruction needs and the system lacks."""
    return [] if find_tool("FITUNPACK_HPATCHZ", ["hpatchz"]) else ["hpatchz"]


def space(pack_bytes):
    """Estimated final and scratch bytes, from the size of the pack."""
    return pack_bytes * 13 // 10, pack_bytes * 23 // 10


def rebuild(out, manifest, names, run, log, *, on_bytes=None):
    """Publish the missing ``names``. Every file must match its installer MD5 first."""
    absent = missing_tools()
    if absent:
        raise ArchiveError(f"inner pack: missing dependency ({', '.join(absent)})")
    pack, patch = (checked_path(out, name) for name in (PACK, PATCH))
    for path in (pack, patch):
        if not path.is_file():
            raise ArchiveError(f"inner pack: missing input {path.name}")
    work = checked_path(out, WORK_NAME)
    work.mkdir(mode=0o700, exist_ok=True)
    _, scratch = space(pack.stat().st_size)
    if shutil.disk_usage(work).free < scratch:
        raise ArchiveError(f"inner pack reconstruction needs about {scratch} free bytes")

    with TemporaryDirectory(prefix="inner-pack-", dir=work) as directory:
        stage = Path(directory)
        converted, patched, tree = stage / "inner.fsb", stage / "inner.arc", stage / "files"
        log(f"  converting {PACK} to FSB5")
        convert(pack, converted)
        log(f"  applying {PATCH}")
        run([
            find_tool("FITUNPACK_HPATCHZ", ["hpatchz"]), "-s-1g", converted, patch, patched,
        ], log, timeout=3600, output=stage / "hpatchz.log")
        converted.unlink()

        info = inspect_archive(patched, file_records=True)
        payloads = [block for block in info.blocks if block.packed_size]
        if any(block.method != "storing" for block in payloads):
            raise ArchiveError("inner pack: the rebuilt archive is not stored uncompressed")
        entries = {
            entry.path for block in info.blocks for entry in block.files if not entry.is_directory
        }
        unknown = sorted(set(names) - entries)
        if unknown:
            raise ArchiveError(f"inner pack does not provide {unknown[0]}")
        extract_solid(
            patched, [(patched, block.offset, block.packed_size) for block in payloads], tree,
            on_bytes=on_bytes,
        )
        patched.unlink()

        for name in names:
            if _hash_file(checked_path(tree, name), "md5") != manifest[name]:
                raise ArchiveError(f"inner pack: {name} does not match the installer MD5")
        for name in names:
            target = checked_path(out, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tree / name, target)
    log(f"  rebuilt {len(names)} files from {PACK}")
