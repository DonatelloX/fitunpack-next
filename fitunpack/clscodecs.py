"""Run installer CLS codecs that have no Linux decoder, without Wine.

The installer's own programs are loaded natively: the 64-bit Lollypop programs
by ``_native/clsexe.cpp`` and the 32-bit MSC library by ``_native/clsmsc.cpp``.
Only the SHA-256 pins in ``native.PINS`` are run, and the decoded files have to
match their FreeArc CRCs.
"""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .workers import worker

# Method name to helper file.
HELPERS = {
    "lollypop": "cls-lollypop_x64.exe",
    "lollypop2": "cls-lollypop2_x64.exe",
    "msc": "CLS-MSC.dll",
}


def missing(method):
    """Name the programs a method needs and the system lacks."""
    return [name for name in ("g++",) if not shutil.which(name)]


def decode(method, helper, source, target, log, *, output):
    """Decode the file ``source`` to ``target``. The caller has checked the helper pin."""
    from .native import run

    name = method.split(":", 1)[0]
    absent = missing(name)
    if absent:
        raise ArchiveError(f"{name}: missing dependency ({', '.join(absent)})")
    runner = worker("clsmsc" if name == "msc" else "clsexe", log)
    with TemporaryDirectory(prefix="cls-stage-", dir=target.parent) as directory:
        result = Path(directory) / "out"
        run([runner, helper, source, result], log, timeout=14400, output=output)
        if not result.is_file() or not result.stat().st_size:
            raise ArchiveError(f"{name}: the decoder wrote no output")
        os.replace(result, target)
