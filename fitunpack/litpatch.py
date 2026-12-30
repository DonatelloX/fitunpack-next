"""Apply the literal `.x2` corrections an installer runs after unpacking.

A `name.x2` file holds the final size of `name` followed by (offset, bytes)
records that overwrite it in place. A file is replaced only when the corrected
copy matches an MD5 listed by the installer or by the repack's own lists.
"""

import hashlib
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .reconstruct import checked_path
from .resource_map import read_literal_patch

SUFFIX = ".x2"
_LINE = re.compile(r"([0-9a-fA-F]{32})\s+\*?(.+)")
CHUNK = 4 << 20


def targets(paths):
    """Names (as listed) that have a literal patch next to them."""
    names = {str(path).lower(): str(path) for path in paths}
    return sorted(
        names[name[:-len(SUFFIX)]]
        for name in names
        if name.endswith(SUFFIX) and name[:-len(SUFFIX)] in names
    )


def shipped_checksums(out, paths, language=None):
    """MD5s from extracted `_Redist/fitgirl.md5` lists, or one language's list."""
    accepted = {}
    for path in paths:
        parts = str(path).lower().split("/")
        if parts[-2:] != ["_redist", "fitgirl.md5"]:
            continue
        if language and parts[:-2] != [language.lower()]:
            continue
        listing = checked_path(out, str(path))
        if not listing.is_file():
            continue
        for line in listing.read_text(encoding="latin-1").splitlines():
            match = _LINE.fullmatch(line.strip())
            if match:
                name = match[2].replace("\\", "/").removeprefix("../").lower()
                accepted.setdefault(name, set()).add(match[1].lower())
    return accepted


def _corrected(source, target, size, patches, on_bytes):
    """Copy source with the patches applied; return both MD5s."""
    before, after = hashlib.md5(), hashlib.md5()
    position, index = 0, 0
    with source.open("rb") as stream, target.open("wb") as output:
        while chunk := stream.read(CHUNK):
            before.update(chunk)
            data = bytearray(chunk)
            end = position + len(data)
            while index < len(patches) and patches[index][0] < end:
                offset, literal = patches[index]
                first, last = max(offset, position), min(offset + len(literal), end)
                data[first - position:last - position] = literal[first - offset:last - offset]
                if offset + len(literal) > end:
                    break
                index += 1
            after.update(data)
            output.write(data)
            position = end
            if on_bytes:
                on_bytes(len(data))
    if position != size:
        raise ArchiveError(f"{source.name}: size differs from its x2 patch")
    return before.hexdigest(), after.hexdigest()


def apply(out, names, accepted, log, *, on_bytes=None):
    """Patch each named file, skipping those that are already correct.

    `accepted` maps lower-case names to the MD5s the patched file may have.
    """
    out = Path(out)
    for name in names:
        source = checked_path(out, name)
        expected = accepted.get(name.lower())
        if not expected:
            raise ArchiveError(f"POSTPROCESS_UNSUPPORTED no checksum to verify the patched {name}")
        size, patches = read_literal_patch(checked_path(out, name + SUFFIX))
        if not source.is_file() or source.stat().st_size != size:
            raise ArchiveError(f"{name}: size differs from its x2 patch")
        with TemporaryDirectory(prefix=".fitunpack-x2-", dir=source.parent) as directory:
            staged = Path(directory) / "patched"
            before, after = _corrected(source, staged, size, patches, on_bytes)
            # Some language lists want the file unpatched (Russian, in the known
            # repack), so a matching original must not suppress the correction.
            if after not in expected:
                if before in expected:
                    log(f"  {name} already matches its MD5; patch not applied")
                    continue
                raise ArchiveError(f"{name}: patched output does not match its MD5")
            if before == after:
                continue
            os.replace(staged, source)
        log(f"  patched {name} ({len(patches)} records, MD5 verified)")
