"""Extraction: drive innoextract (metadata) and unarc/arc (FreeArc data) per archive."""

from __future__ import annotations

import configparser
import ctypes.util
import fnmatch
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .arc import ArchiveError, MKW_POLYNOMIAL, inspect_archive
from .progress import Progress

STATE_NAME = ".fitunpack-state.json"


class ToolMissing(RuntimeError):
    pass


class ExtractError(RuntimeError):
    pass


def native_tool(tool: str) -> bool:
    """Reject PE files even when renamed, avoiding Linux binfmt Wine handlers."""
    if os.name == "nt":
        return True
    if tool.lower().endswith(".exe"):
        return False
    try:
        with Path(shutil.which(tool) or tool).open("rb") as stream:
            return stream.read(2) != b"MZ"
    except OSError:
        return False


def find_tool(env_var: str, names: list[str]) -> str | None:
    override = os.environ.get(env_var)
    if override:
        return override if native_tool(override) else None
    for n in names:
        found = shutil.which(n)
        if found and native_tool(found):
            return found
    return None


@dataclass
class Job:
    archive: Path
    subdir: str = ""  # relative to output dir


# (setup sha256, archive metadata digest) -> {archive entry: installer path}.
# FreeArc stores these files without directories; the installer's manifest
# (app/_Redist/fitgirl.md5) gives the paths. Each entry must be checked against
# that manifest before it is added.
OUTPUT_LAYOUTS = {
    (
        "9750b0297dc332b068e223a4deccdafed49bb6523ee607a05f71249d6fe4d0e8",
        "bbf01b39c261bf06d386de9aa42f8dc2d8d657b0abe65a903f07f5f71870b4fc",
    ): {
        "Sonic_Superstars.nsp": "data/games/Sonic_Superstars.nsp",
        "Sonic_Superstars_DLC.nsp": "DLC/Sonic_Superstars_DLC.nsp",
    },
    (
        "6f0906a659af528ef3fb4793ffe7a6a6d0f8d96f33c86c640927840affb507c8",
        "919b35488f96654a93945808f680c7cbaf1e6b58ed003a95caf95309af5aaaae",
    ): {
        "LM2HD.nsp": "data/games/LM2HD.nsp",
    },
}


def output_layout(setup_id, info):
    """Return installer paths for files stored without directories in FreeArc."""
    from .safety import metadata_digest

    layout = OUTPUT_LAYOUTS.get((setup_id, metadata_digest(info)))
    return dict(layout) if layout else {}


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def records_from_setup(setup: Path, root: Path, workdir: Path) -> list[Job] | None:
    """Try to read ISDone-style records.inf out of setup.exe via innoextract.

    Returns None if innoextract is unavailable or no records.inf is found; callers
    then fall back to treating every fg-*.bin as an archive extracted to the root.
    """
    innoextract = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
    if not innoextract:
        return None
    try:
        subprocess.run(
            [innoextract, "--silent", "--include", "records.inf", "-d", str(workdir), str(setup)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    rec = next(
        (
            p
            for p in workdir.rglob("*")
            if p.is_file() and p.name.lower() == "records.inf"
        ),
        None,
    )
    if rec is None:
        return None
    # Real repacks ship a records.inf that is not always an INI file (yours is just numbers),
    # so anything we can't parse as [RecordN] sections means "no plan": use the fallback.
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str.lower  # type: ignore[assignment]
    try:
        cp.read_string(rec.read_text(encoding="utf-8", errors="replace"))
    except (configparser.Error, ValueError, OSError):
        return None
    jobs: list[Job] = []
    for section in cp.sections():
        if not section.lower().startswith("record"):
            continue
        src = cp[section].get("source", "")
        out = cp[section].get("output", "")
        name = Path(src.replace("\\", "/")).name
        if not name:
            continue
        sub = re.sub(r"^\{app\}[\\/]*", "", out).replace("\\", "/").strip("/")
        if sub.startswith("{"):  # unresolved constant we don't understand
            sub = ""
        archive = root / name
        if archive.is_file():
            jobs.append(Job(archive, sub))
    return jobs or None


def plan_jobs(
    root: Path,
    setup: Path | None,
    bins: list[Path],
    selective: list[Path],
    select: list[str],
) -> tuple[list[Job], str]:
    """Decide which archives to extract. Returns (jobs, how_planned)."""
    wanted_selective = set()
    for pat in select:
        for p in selective:
            if pat.lower() == "all" or fnmatch.fnmatch(p.name.lower(), pat.lower()):
                wanted_selective.add(p)

    jobs: list[Job] | None = None
    how = "fallback: all fg-*.bin extracted into output root"
    if setup is not None:
        with tempfile.TemporaryDirectory(prefix="fitunpack-") as td:
            jobs = records_from_setup(setup, root, Path(td))
        if jobs:
            how = "records.inf from setup.exe"
    if not jobs:
        jobs = [Job(p) for p in sorted(bins, key=_natural_key)]
    else:
        listed = {j.archive for j in jobs}
        # archives listed in records but selective and not chosen are skipped
        jobs = [
            j
            for j in jobs
            if j.archive not in set(selective) or j.archive in wanted_selective
        ]
        # selective archives chosen but absent from records still get extracted
        jobs += [
            Job(p)
            for p in sorted(wanted_selective, key=_natural_key)
            if p not in listed
        ]
    if not how.startswith("records"):
        jobs += [Job(p) for p in sorted(wanted_selective, key=_natural_key)]
    if setup is not None and not how.startswith("records"):
        from . import rtool
        from .arc import inspect_archive
        from .compatibility import profile_id

        if any(job.archive.name == "fg-01.bin" for job in jobs) and profile_id(setup) == rtool.SETUP:
            for index, job in enumerate(jobs):
                if job.archive.name != "fg-01.bin":
                    continue
                try:
                    info = inspect_archive(job.archive, file_records=True)
                except (ArchiveError, OSError):
                    break
                if rtool.matches(rtool.SETUP, info):
                    jobs[index] = Job(job.archive, "data/games")
                    how = "CrossWorlds installer layout"
                break
    return jobs, how


def load_state(out: Path) -> dict:
    try:
        return json.loads((out / STATE_NAME).read_text())
    except (OSError, ValueError):
        return {"done": []}


def save_state(out: Path, state: dict) -> None:
    tmp = out / (STATE_NAME + ".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(out / STATE_NAME)


# Codecs FreeArc repacks commonly chain. FreeArc calls these through [External compressor:*]
# sections in arc.ini (which must sit next to the arc/unarc binary), so they have to be
# installed and findable on PATH (or via --tools-dir) for extraction to succeed.
KNOWN_CODECS = ["srep", "xtool", "precomp", "lolz", "zstd", "7z"]


def build_command(tool: str, dest: Path, archive: Path) -> list[str]:
    """Build a native extractor command; never invoke Wine or a PE executable."""
    if not native_tool(tool):
        raise ToolMissing(
            f"{tool} is not an available native extractor; Wine fallback is disabled"
        )
    # FreeArc's unarc/arc: x = extract with paths, -o+ overwrite, -dp = destination dir.
    # unarc checks per-file CRCs and exits non-zero on any mismatch.
    return [tool, "x", "-o+", f"-dp{dest}", str(archive)]


def codec_hint(output: str) -> str:
    """If the failure output mentions a known codec, say which one to check."""
    low = output.lower()
    found = [c for c in KNOWN_CODECS if c in low]
    missing = [c for c in found if not find_tool("", [c])]
    if missing:
        return (
            "\nhint: the archive uses "
            + ", ".join(missing)
            + ", which was not found on PATH. "
            "Install it (or use --tools-dir) and make sure arc.ini sits next to your arc/unarc binary."
        )
    if found:
        return (
            "\nhint: the archive uses "
            + ", ".join(found)
            + ". Check that arc.ini defines it as an "
            "external compressor and that it runs on this system (see 'fitunpack --doctor')."
        )
    return ""


def doctor() -> list[tuple[str, str | None, str]]:
    """Report which helper tools are available. Returns (name, path_or_None, purpose)."""
    wanted = [
        (
            "innoextract",
            find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"]),
            "default extraction requirement",
        ),
        ("srep", find_tool("FITUNPACK_SREP", ["srep"]), "stage-needed"),
        (
            "fitunpack-dispack",
            find_tool("FITUNPACK_DISPACK", ["fitunpack-dispack"]),
            "stage-needed",
        ),
        (
            "hpatchz",
            find_tool("FITUNPACK_HPATCHZ", ["hpatchz"]),
            "reconstruction-needed",
        ),
        (
            "fitunpack-folder-zstd",
            find_tool("FITUNPACK_FOLDER_ZSTD", ["fitunpack-folder-zstd"]),
            "MKW reconstruction needs Zstandard 1.4.0",
        ),
        (
            "fitunpack-recon",
            find_tool("FITUNPACK_RECON", ["fitunpack-recon"]),
            "optional worker for Precomp stages and DEFLATE reconstruction",
        ),
        (
            "fitunpack-freearc",
            find_tool("FITUNPACK_FREEARC", ["fitunpack-freearc"]),
            "optional worker for FreeArc codecs (GRZip, LZP, Dict, LZMA, Tornado, ...)",
        ),
        ("cc", find_tool("", ["cc"]), "compile tool (needed by stage)"),
        ("g++", find_tool("", ["g++"]), "compile tool (needed by stage)"),
        (
            "libzstd",
            ctypes.util.find_library("zstd"),
            "stage-needed; development headers must be installed",
        ),
        (
            "unarc / arc",
            find_tool("FITUNPACK_UNARC", ["unarc", "arc"]),
            "optional --external extractor",
        ),
    ]
    for c in KNOWN_CODECS:
        if c != "srep":
            wanted.append((c, find_tool("", [c]), "optional external codec"))
    return wanted


def run_archive(
    tool: str, job: Job, out: Path, log, tools_dir: str | None = None, progress=None
) -> None:
    dest = out / job.subdir if job.subdir else out
    dest.mkdir(parents=True, exist_ok=True)
    cmd = build_command(tool, dest, job.archive)
    env = dict(os.environ)
    if tools_dir:
        env["PATH"] = str(tools_dir) + os.pathsep + env.get("PATH", "")
    log(f"  $ {' '.join(cmd)}")
    progress = progress or Progress(log, enabled=False)
    size = job.archive.stat().st_size
    with progress.stage(Path(tool).name, input_size=size, children=True):
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            env=env,
        )
    if proc.returncode != 0:
        tail = "\n".join(proc.stdout.strip().splitlines()[-15:])
        hint = codec_hint(proc.stdout)
        if "descriptor failed CRC check" in proc.stdout:
            try:
                info = inspect_archive(job.archive)
            except (ArchiveError, OSError):
                pass
            else:
                if info.polynomial == MKW_POLYNOMIAL:
                    methods = list(
                        dict.fromkeys(b.method for b in info.blocks if b.packed_size)
                    )
                    hint += (
                        "\nhint: native metadata checks pass with this repack's custom CRC "
                        "polynomial 0x0895171b. The selected extractor rejects that variant. "
                        "Payload methods: "
                        + "; ".join(methods)
                        + ". The default built-in pipeline supports this observed custom "
                        "variant; remove --external to try it. Other variants may remain unsupported."
                    )
        raise ExtractError(
            f"{job.archive.name} failed (exit {proc.returncode}):\n{tail}" + hint
        )


def extract(
    jobs: list[Job],
    out: Path,
    tool: str,
    resume: bool = True,
    log=print,
    tools_dir: str | None = None,
    setup: Path | None = None,
    farc: str | None = None,
    automatic: bool = False,
    ram_limit_mb: int | None = None,
    keep_intermediate: bool = False,
    progress=None,
    work_dir: Path | None = None,
    threads: int | None = None,
    language: str | None = None,
) -> dict | None:
    """Extract every job. Native modes return the manifest once it is verified."""
    progress = progress or Progress(log, enabled=False)
    if tool == "built-in native" or farc:
        from .native import extract_native

        try:
            return extract_native(
                jobs, out, setup, resume=resume, log=log, farc=farc, automatic=automatic,
                ram_limit_mb=ram_limit_mb, keep_intermediate=keep_intermediate, progress=progress,
                work_dir=work_dir, threads=threads, language=language,
            )
        except (
            ArchiveError,
            OSError,
            ValueError,
            subprocess.CalledProcessError,
        ) as error:
            raise ExtractError(str(error)) from error
    log = progress.log
    out.mkdir(parents=True, exist_ok=True)
    state = load_state(out) if resume else {"done": []}
    t0 = time.time()
    progress.plan(sum(job.archive.stat().st_size for job in jobs))
    for i, job in enumerate(jobs, 1):
        key = job.archive.name
        progress.start_archive(key, job.archive.stat().st_size, 1)
        if key in state["done"]:
            log(f"[{i}/{len(jobs)}] {key}: already done, skipping")
            progress.finish_archive()
            continue
        log(f"[{i}/{len(jobs)}] {key}")
        run_archive(tool, job, out, log, tools_dir, progress)
        progress.finish_archive()
        state["done"].append(key)
        save_state(out, state)
    log(f"extraction finished in {time.time() - t0:.0f}s")
    try:
        (out / STATE_NAME).unlink()
    except OSError:
        pass
    return None
