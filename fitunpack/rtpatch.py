"""Apply an installer's RTPatch package (`Data/Patch.pak`) natively.

The engine is the installer's own 32-bit `patchw32.dll`, pinned by hash and run
by `_native/rtpatch.cpp`: the game folder is only read, patched files land in a
staging folder, and each file the package names is published only when its MD5
matches the installer's or the repack's lists.
"""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .arc import ArchiveError
from .process import run_active
from .reconstruct import checked_path, existing_path
from .verify import _hash_file
from .workers import worker
from .workspace import WORK_NAME

ENGINE = "tmp/patchw32.dll"
ENGINE_SHA256 = "dbe7658ba0124513cd0aca39fd9954dc29e3502f288a32e49d5fa6a97420f7f0"
# Engine message 7 announces each file it processes.
_FILE = re.compile(r"^rtpatch\[7\]: (.+)$", re.MULTILINE)


def packages(out, paths):
    """Extracted files that are RTPatch packages."""
    found = []
    for path in paths:
        if str(path).lower().rsplit("/", 1)[-1] != "patch.pak":
            continue
        source = checked_path(out, str(path))
        if source.is_file():
            with source.open("rb") as stream:
                if stream.read(2) == b"K*":
                    found.append(str(path))
    return found


def _engine(setup, tool, directory):
    if not setup or not tool:
        raise ArchiveError("POSTPROCESS_UNSUPPORTED RTPatch needs setup.exe and innoextract")
    subprocess.run(
        [tool, "--silent", "--output-dir", directory, "--include", ENGINE, str(setup)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300,
    )
    engine = Path(directory) / ENGINE
    if not engine.is_file() or hashlib.sha256(engine.read_bytes()).hexdigest() != ENGINE_SHA256:
        raise ArchiveError("POSTPROCESS_UNSUPPORTED unknown RTPatch engine in setup.exe")
    return engine


def apply(out, package, accepted, setup, tool, log):
    """Patch the files named by one package. `accepted` maps names to MD5s."""
    out = Path(out)
    work = checked_path(out, WORK_NAME)
    work.mkdir(mode=0o700, exist_ok=True)
    source = checked_path(out, package)
    folder = Path(package).parent
    with TemporaryDirectory(prefix="rtpatch-", dir=work) as directory:
        stage = Path(directory)
        engine = _engine(setup, tool, stage / "engine")
        runner = worker("rtpatch", log)
        log(f"  applying RTPatch package {package}")
        messages = stage / "messages.txt"
        try:
            with messages.open("wb") as output:
                run_active(
                    [str(runner), str(engine), str(out), str(stage), package.replace("/", "\\")],
                    timeout=3600, stdout=output, stderr=output,
                )
        except subprocess.CalledProcessError as error:
            tail = messages.read_text("latin-1").strip().splitlines()[-3:]
            raise ArchiveError(f"RTPatch failed: {' | '.join(tail)}") from error
        names = _FILE.findall(messages.read_text("latin-1"))
        if not names:
            raise ArchiveError("RTPatch reported no files")

        staged = stage / "g"
        written = {
            path.relative_to(staged).as_posix().lower(): path
            for path in staged.rglob("*") if path.is_file()
        }
        publish = []
        for name in names:
            relative = (folder / name.replace("\\", "/")).as_posix()
            result = written.pop(relative.lower(), None)
            current = result or existing_path(out, relative)
            expected = accepted.get(relative.lower())
            if not expected or not current.is_file() or _hash_file(current, "md5") not in expected:
                raise ArchiveError(f"{relative}: RTPatch result does not match its MD5")
            if result:
                publish.append((result, checked_path(out, result.relative_to(staged).as_posix())))
        if written:
            raise ArchiveError(f"RTPatch wrote unexpected files: {', '.join(sorted(written))}")
        for result, target in publish:
            os.replace(result, target)
    log(f"  {source.name}: {len(names)} files patched, MD5 verified")
