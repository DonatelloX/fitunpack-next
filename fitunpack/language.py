"""Do what the installer's language choice does: install one language folder.

Multi-language repacks unpack `<code>/...` folders, each with its documents and
`_Redist/fitgirl.md5`, the MD5 list of the finished installation.
"""

import os
import shutil
from pathlib import Path

from .arc import ArchiveError
from .reconstruct import checked_path, manifest_entries

LISTING = "_Redist/fitgirl.md5"


def listing(out, language):
    path = checked_path(out, f"{language}/{LISTING}")
    if not path.is_file():
        found = sorted(p.parent.parent.name for p in Path(out).glob(f"*/{LISTING}"))
        raise ArchiveError(
            f"no language {language!r} in this repack (available: {', '.join(found) or 'none'})"
        )
    return path


def install(out, language, log):
    """Copy the language folder over the game folder and return its MD5 list."""
    manifest = manifest_entries(listing(out, language))
    folder = checked_path(out, language)
    # Lists and files may differ in letter case, which Windows ignores.
    names = {name.lower(): name for name in manifest}
    copied = 0
    for source in sorted(folder.rglob("*")):
        relative = source.relative_to(folder).as_posix()
        if not source.is_file() or relative.lower() == LISTING.lower():
            continue
        target = checked_path(out, names.get(relative.lower(), relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".fitunpack-{target.name}")
        shutil.copyfile(source, staged)
        os.replace(staged, target)
        copied += 1
    log(f"  installed language {language}: {copied} files")
    return manifest
