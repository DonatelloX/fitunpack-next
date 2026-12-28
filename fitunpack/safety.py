"""Keep source archives apart from everything this program writes or deletes."""

import hashlib
import json
import os
from pathlib import Path

from .arc import ArchiveError

RESERVED_PREFIX = ".fitunpack"


def source_files(repack):
    """Every input of a repack: archives, installer and checksum lists."""
    return [*repack.all_bins, *([repack.setup] if repack.setup else []), *repack.checksum_files]


def _same(left, right):
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def output_conflict(out, sources):
    """Return why extracting into ``out`` could touch a source, or None.

    Directories are compared by identity, so links, bind mounts and names that
    differ only in case on a Windows drive are covered.
    """
    for source in sources:
        for path in dict.fromkeys((Path(source).absolute(), Path(source).resolve())):
            for folder in path.parents:
                if folder == out or _same(folder, out):
                    return (
                        f"in-place extraction is refused: the output folder {out} contains the "
                        f"source file {source}; choose a separate folder with -o"
                    )
    return None


def check_archive_paths(info, archive):
    """Reject archive entries that would land in this program's own files."""
    for block in info.blocks:
        for entry in block.files:
            parts = entry.path.replace("\\", "/").split("/")
            if any(part.lower().startswith(RESERVED_PREFIX) for part in parts):
                raise ArchiveError(f"{archive.name}: entry uses a reserved name: {entry.path}")


def metadata_digest(info):
    """Digest of the archive directory. Ties a checkpoint to the archive contents."""
    record = [
        [block.method, block.offset, block.packed_size,
         [[entry.path, entry.size, entry.crc, entry.is_directory] for entry in block.files]]
        for block in info.blocks
    ]
    return hashlib.sha256(json.dumps([info.polynomial, record]).encode()).hexdigest()


def export_conflict(files, targets, sources, intermediates=()):
    """Return why an export would read or replace a file it must not, or None."""
    for target in targets:
        if any(_same(target, source) for source in sources):
            return f"the export would replace a source file: {target}"
        if any(part.startswith(RESERVED_PREFIX) for part in Path(target).parts):
            return f"the export cannot be written among resume data: {target}"
    for file in files:
        if any(_same(file, source) for source in sources):
            return f"source archives cannot be exported: {file}"
        if any(part.startswith(RESERVED_PREFIX) for part in Path(file).parts):
            return f"resume data cannot be exported: {file}"
        if any(_same(file, path) for path in intermediates):
            return (
                f"{file} only serves the reconstruction; list it in --export-manifest "
                "to export it on purpose"
            )
    return None
