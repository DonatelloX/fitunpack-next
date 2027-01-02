"""fitunpack command line interface."""

from __future__ import annotations

import argparse
import re
from dataclasses import replace
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from . import __version__, steam
from . import language as languages
from .arc import ArchiveError, inspect_archive
from .config import load_config
from .extract import ExtractError, ToolMissing, doctor, extract, find_tool, plan_jobs
from .progress import Progress
from .resources import report_scope
from .scan import scan
from .space import Estimate, SpaceError, estimate_space, estimate_work_dir, same_filesystem
from .safety import output_conflict, source_files
from .terminal import decorated
from .verify import Integrity, previous, unverified, verify
from .workspace import check_work_root, work_folder

EXIT_OK, EXIT_VERIFY, EXIT_USAGE, EXIT_EXTRACT, EXIT_STEAM = 0, 1, 2, 3, 4


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fitunpack",
        description="Verify and unpack a repack folder without running the Windows installer.",
        epilog="Run fitunpack download --help for the optional Easy Downloader integration.",
    )
    p.add_argument(
        "folder",
        nargs="?",
        help="folder containing setup.exe, fg-*.bin and the checksum list",
    )
    p.add_argument(
        "--doctor",
        action="store_true",
        help="show which helper tools/codecs are installed, then exit",
    )
    p.add_argument(
        "--add-to-steam",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="after extracting, add the game to Steam as a shortcut (default: off, or config.ini)",
    )
    p.add_argument(
        "--steam-only",
        action="store_true",
        help="treat FOLDER as an already-extracted game and only add it to Steam",
    )
    p.add_argument(
        "--name", help="Steam shortcut name (default: cleaned-up folder name)"
    )
    p.add_argument("--exe", help="game executable for the shortcut (default: guessed)")
    p.add_argument(
        "--icon",
        help="icon image for the shortcut (default: shipped .ico or extracted from the exe)",
    )
    p.add_argument(
        "--proton",
        metavar="TOOL",
        help="Steam compatibility tool, e.g. proton_experimental",
    )
    p.add_argument(
        "--steam-dir",
        metavar="DIR",
        help="Steam install dir (default: ~/.local/share/Steam)",
    )
    p.add_argument(
        "--steam-user",
        metavar="ID",
        help="Steam user id folder in userdata/ (default: most recent)",
    )
    p.add_argument(
        "--tools-dir",
        metavar="DIR",
        help="extra directory searched first for codec tools (srep, xtool, precomp, ...)",
    )
    p.add_argument(
        "-o", "--output", help="output directory (default: output_dir from config.ini or /mnt/d/Games, plus <Game Name>)"
    )
    p.add_argument(
        "--verify-only", action="store_true", help="check integrity and stop"
    )
    p.add_argument(
        "--skip-verify",
        action="store_true",
        help="extract without checking the shipped checksums",
    )
    p.add_argument(
        "--select",
        action="append",
        default=[],
        metavar="PATTERN",
        help="also extract optional/selective archives matching a glob, or 'all' (repeatable)",
    )
    p.add_argument(
        "--threads",
        type=int,
        default=None,
        help="hashing threads (default 4, or config.ini) and, when given here, farc worker threads",
    )
    p.add_argument(
        "--no-resume",
        action="store_true",
        help="ignore saved progress and extract everything again",
    )
    p.add_argument(
        "--list",
        action="store_true",
        help="show what was found and the extraction plan, then exit",
    )
    p.add_argument(
        "--inspect-archives",
        action="store_true",
        help="decode FreeArc metadata natively and report payload methods, then exit",
    )
    p.add_argument(
        "--check-compatibility",
        action="store_true",
        help="check native payload methods and available helpers without decoding",
    )
    p.add_argument(
        "--codec-report",
        action="store_true",
        help="describe the validation of each codec variant; with FOLDER, only its methods",
    )
    p.add_argument(
        "--probe-payload", action="store_true",
        help="with --check-compatibility, decode the start of payloads of known codec families "
             "to identify their format; slow on large blocks, writes no files",
    )
    p.add_argument(
        "--reuse-verification", action="store_true",
        help="accept the saved result of an earlier checksum pass for archives that did not change",
    )
    p.add_argument(
        "--inspect-installer", action="store_true",
        help="list the files inside setup.exe with hashes, versions and imports, without running it",
    )
    p.add_argument(
        "--component-report", action="store_true",
        help="identify the codec programs inside setup.exe and their native Linux replacements",
    )
    p.add_argument(
        "--backend-report", action="store_true",
        help="describe each decoder program, its license, platforms and installation",
    )
    p.add_argument(
        "--report-json", metavar="FILE",
        help="also write the installer or backend report as JSON to a new file, or only JSON with '-'",
    )
    p.add_argument("--version", action="version", version=f"fitunpack {__version__}")
    extraction = p.add_mutually_exclusive_group()
    extraction.add_argument(
        "--native",
        action="store_true",
        help="force the built-in native codec pipeline for every archive",
    )
    extraction.add_argument(
        "--external",
        action="store_true",
        help="use an installed FreeArc unarc/arc extractor instead",
    )
    extraction.add_argument(
        "--farc",
        action="store_true",
        help="use farc with archive verification and resume (pinned CrossWorlds uses its native profile)",
    )
    extraction.add_argument(
        "--auto",
        action="store_true",
        help="select a verified decoder profile for each archive (default)",
    )
    p.add_argument(
        "--interactive-pause", action="store_true",
        help="enable P to pause or resume the process and its workers",
    )
    p.add_argument(
        "--no-progress", action="store_true",
        help="do not show the stage, completion percentage and throughput",
    )
    cleaning = p.add_mutually_exclusive_group()
    cleaning.add_argument(
        "--cleanup", action="store_true",
        help="after the installer manifest is verified, delete the intermediates no longer needed",
    )
    cleaning.add_argument(
        "--cleanup-dry-run", action="store_true",
        help="verify existing output, list the files --cleanup would delete and the space to recover",
    )
    cleaning.add_argument(
        "--keep-intermediate", action="store_true",
        help="keep every decoded stage file next to the resume data",
    )
    p.add_argument(
        "--work-dir", metavar="DIR",
        help="keep resume data and scratch here, e.g. on ext4, and copy verified files to the output",
    )
    p.add_argument(
        "--ram-limit-mb", type=int, metavar="MIB",
        help="limit the memory of fitunpack and all its workers (cgroup v2, needs systemd-run)",
    )
    exporting = p.add_argument_group("container export")
    exporting.add_argument(
        "--export-nsp", action="store_true",
        help="after the extraction, pack selected output files unchanged into one PFS0/NSP container",
    )
    exporting.add_argument(
        "--export-source", metavar="SUBDIR",
        help="output subdirectory to pack (default: the only one with matching files)",
    )
    exporting.add_argument(
        "--export-include", action="append", default=[], metavar="PATTERN",
        help="file names to pack (repeatable, default: *.nca)",
    )
    exporting.add_argument(
        "--export-manifest", type=Path, metavar="FILE",
        help="pack the files of a pfs0 manifest, relative to the output directory",
    )
    exporting.add_argument(
        "--export-output", metavar="FILE", help="container path (default: <output>/<output name>.nsp)"
    )
    exporting.add_argument(
        "--export-overwrite", action="store_true", help="replace an existing container"
    )
    p.add_argument("--stage-decoders", type=Path, help="authorize local stream decoders from a local JSON manifest")
    p.add_argument("--farc-ram-limit-mb", type=int, help="farc SREP history budget in MiB")
    final = p.add_mutually_exclusive_group()
    final.add_argument("--verify-final", action="store_true", help="verify the final installer MD5 manifest")
    final.add_argument("--postprocess-only", action="store_true", help="resume reconstruction from extracted files")
    p.add_argument("--final-manifest", type=Path, help="use this installer manifest with --verify-final")
    p.add_argument(
        "--language", type=language_code, metavar="CODE",
        help="install one language of a multi-language repack (ita, eng, rus, ...)",
    )
    return p


def language_code(value):
    """A language folder name, never a path."""
    if not re.fullmatch(r"[A-Za-z]{2,8}", value):
        raise argparse.ArgumentTypeError(f"not a language code: {value}")
    return value.lower()


class Terminated(KeyboardInterrupt):
    """A termination signal, unwound like Ctrl+C so that scratch is removed."""

    def __init__(self, signum):
        super().__init__()
        self.signum = signum


def main(argv: list[str] | None = None) -> int:
    """Run the CLI with colors and icons on a terminal and plain text elsewhere."""
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["download"]:
        from .download import main as download

        return download(argv[1:])
    with decorated():
        return _guarded(argv)


def _guarded(argv):
    """Turn an interruption into a clean, resumable exit."""

    def terminate(signum, _frame):
        raise Terminated(signum)

    from .backends import local_decoders

    decoder_scope = local_decoders.set(None)
    handlers = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGTERM, signal.SIGHUP):
            handlers[signum] = signal.signal(signum, terminate)
    try:
        return _main(argv)
    except KeyboardInterrupt as error:
        print(
            "\nINTERRUPTED verified archives and completed stages are kept; "
            "run the same command to resume",
            file=sys.stderr,
        )
        return 128 + getattr(error, "signum", signal.SIGINT)
    finally:
        local_decoders.reset(decoder_scope)
        report_scope(lambda message: print(message, file=sys.stderr))
        for signum, handler in handlers.items():
            signal.signal(signum, handler)


def _main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_args)
    if args.interactive_pause:
        if not sys.platform.startswith("linux") or not sys.stdin.isatty():
            parser.error("--interactive-pause requires an interactive Linux terminal")
        from .pause import supervise

        end_of_options = raw_args.index("--") if "--" in raw_args else len(raw_args)
        child_args = [
            arg for arg in raw_args[:end_of_options]
            if not (arg.startswith("--") and "--interactive-pause".startswith(arg))
        ]
        return supervise([
            sys.executable, "-u", "-m", "fitunpack", *child_args, *raw_args[end_of_options:],
        ])
    if args.threads is not None and args.threads <= 0:
        parser.error("--threads must be positive")
    if args.ram_limit_mb is not None:
        from .resources import MINIMUM_MB, ResourceError, enter_scope, in_scope

        if args.ram_limit_mb < MINIMUM_MB:
            parser.error(f"--ram-limit-mb must be at least {MINIMUM_MB}")
        if not in_scope():
            try:
                enter_scope(args.ram_limit_mb, raw_args)
            except ResourceError as error:
                parser.error(str(error))
        if args.farc_ram_limit_mb is None:
            # The SREP history is only one part of the memory that farc uses.
            args.farc_ram_limit_mb = args.ram_limit_mb // 2
    if args.probe_payload and not args.check_compatibility:
        parser.error("--probe-payload requires --check-compatibility")
    if args.reuse_verification and (args.verify_only or args.skip_verify):
        parser.error("--reuse-verification cannot be combined with --verify-only or --skip-verify")
    if args.check_compatibility and (args.verify_only or args.list or args.inspect_archives):
        parser.error("--check-compatibility requires its own report")
    if (args.verify_final or args.postprocess_only) and (
        args.verify_only or args.check_compatibility or args.inspect_archives or args.list
    ):
        parser.error("final output checks require their own report")
    if args.final_manifest and not args.verify_final:
        parser.error("--final-manifest requires --verify-final")
    cleaning = args.cleanup or args.cleanup_dry_run
    if cleaning and (
        args.verify_only or args.check_compatibility or args.inspect_archives or args.list
        or args.doctor or args.steam_only
    ):
        parser.error("cleanup follows an extraction or a final output check")
    if cleaning and args.final_manifest:
        parser.error("cleanup accepts only the manifest embedded in setup.exe")
    if args.cleanup_dry_run and args.postprocess_only:
        parser.error("--cleanup-dry-run does not write output; use it alone or with --verify-final")
    exporting = (
        args.export_source or args.export_include or args.export_manifest or args.export_output
        or args.export_overwrite
    )
    if exporting and not args.export_nsp:
        parser.error("the --export-* options require --export-nsp")
    if args.export_nsp and (
        args.verify_only or args.check_compatibility or args.inspect_archives or args.list
        or args.doctor or args.steam_only or args.verify_final or args.cleanup_dry_run
    ):
        parser.error("--export-nsp follows an extraction or --postprocess-only")
    if args.export_manifest and (args.export_source or args.export_include):
        parser.error("--export-manifest already selects the files")
    args.auto = not (args.native or args.external or args.farc)
    if args.farc_ram_limit_mb is not None and args.farc_ram_limit_mb <= 0:
        parser.error("--farc-ram-limit-mb must be positive")
    if args.tools_dir:
        os.environ["PATH"] = args.tools_dir + os.pathsep + os.environ.get("PATH", "")
    if args.doctor:
        for name, path, purpose in doctor():
            print(
                f"  {'OK     ' if path else 'MISSING'} {name:<12} {path or '-'}  ({purpose})"
            )
        from .compatibility import report_farc

        report_farc()
        return EXIT_OK
    if args.codec_report:
        return codec_report_step(args.folder)
    installer_report = args.inspect_installer or args.component_report
    if args.report_json and not (installer_report or args.backend_report):
        parser.error("--report-json requires --inspect-installer, --component-report or --backend-report")
    if installer_report or args.backend_report:
        if installer_report and not args.folder:
            parser.error("the installer reports need a folder or a setup file")
        return installer_step(args)
    if not args.folder:
        parser.error("folder is required (or use --doctor, --codec-report or --backend-report)")
    cfg = load_config()
    if args.steam_only:
        return steam_step(Path(args.folder), args, cfg)
    try:
        repack = scan(args.folder)
    except NotADirectoryError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE

    print(f"repack folder: {repack.root}")
    print(f"  setup.exe: {repack.setup.name if repack.setup else 'MISSING'}")
    print(
        f"  data archives: {len(repack.bins)}   optional/selective: {len(repack.selective)}"
    )
    print(
        f"  checksum files: {', '.join(c.name for c in repack.checksum_files) or 'none'}"
    )
    for prob in repack.problems():
        print(f"  warning: {prob}")
    if not repack.all_bins and (cleaning or not args.verify_final):
        return EXIT_USAGE

    out = (
        Path(args.output).expanduser().resolve()
        if args.output
        else default_output(repack.root, args, cfg)
    )
    print(f"  output: {out}")
    conflict = output_conflict(out, source_files(repack))
    read_only = (
        args.list or args.verify_only or args.inspect_archives or args.verify_final
        or args.cleanup_dry_run
    ) and not args.cleanup
    if conflict and args.check_compatibility:
        print(f"  warning: {conflict}")
    elif conflict and not read_only:
        print(f"error: {conflict}", file=sys.stderr)
        return EXIT_USAGE
    root = args.work_dir or cfg.get("work_dir")
    args.work_root = Path(root).expanduser().resolve() if root else None
    if args.work_root:
        try:
            check_work_root(args.work_root, out, repack.root.resolve())
        except ArchiveError as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_USAGE
        if args.external and args.work_dir:
            parser.error("--external writes directly to the output and cannot use --work-dir")

    progress = Progress(enabled=not args.no_progress)
    if args.verify_final or args.cleanup_dry_run:
        from .postprocess import load_final_manifest, report_manifest, verify_final_manifest
        from .reconstruct import manifest_entries

        try:
            if args.final_manifest:
                manifest = manifest_entries(args.final_manifest)
            else:
                innoextract = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
                manifest = load_final_manifest(repack.setup, innoextract) if repack.setup and innoextract else {}
                if not manifest and args.language:
                    manifest = manifest_entries(languages.listing(out, args.language))
            if not manifest:
                print("FINAL_OUTPUT_UNVERIFIED installer manifest unavailable")
                return EXIT_EXTRACT
            report = verify_final_manifest(out, manifest, inventory=True, progress=progress)
            report_manifest(report, print, inventory=True)
            if not report.verified:
                if cleaning:
                    print("CLEANUP_BLOCKED the final output is not verified; nothing was removed")
                return EXIT_EXTRACT
            return clean_output(repack, args, cfg, out, manifest) if cleaning else EXIT_OK
        except (ArchiveError, OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"FINAL_OUTPUT_UNVERIFIED {error}", file=sys.stderr)
            return EXIT_EXTRACT

    jobs, how = planned_jobs(repack, args, cfg)
    if args.list:
        print(f"plan ({how}):")
        for j in jobs:
            print(f"  {j.archive.name} -> {j.subdir or '.'}")
        return EXIT_OK

    if args.stage_decoders and not (args.verify_only or args.inspect_archives):
        from .backends import local_decoders
        from .stage_decoders import load

        if not args.auto:
            parser.error("--stage-decoders requires automatic selection")
        try:
            local_decoders.set(load(args.stage_decoders))
        except (OSError, KeyError, TypeError, ValueError) as error:
            print(f"error: stage decoder manifest: {error}", file=sys.stderr)
            return EXIT_USAGE

    if args.check_compatibility:
        from .compatibility import check_compatibility

        try:
            from .compatibility import find_farc

            mode = "auto" if args.auto else "farc" if args.farc else "external" if args.external else "native"
            archives = [(job.archive, inspect_archive(job.archive, file_records=True)) for job in jobs]

            def report_space(setup_id, backends):
                if args.work_root and not same_filesystem(args.work_root, out):
                    for estimate in estimate_work_dir(
                        jobs, dict(archives), out, work_folder(out, args.work_root), setup_id,
                        backends, keep_intermediate=args.keep_intermediate,
                    ):
                        estimate.report(print)
                    return
                # Nothing is written here, so hard link support is assumed.
                estimate_space(
                    jobs, dict(archives), out, setup_id, backends,
                    keep_intermediate=args.keep_intermediate, links=True,
                ).report(print)

            ready = check_compatibility(
                archives, repack.setup, farc=find_farc(pinned=True), mode=mode,
                on_plan=report_space, payload=args.probe_payload,
            )
        except (ArchiveError, OSError) as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_EXTRACT
        print("Compatibility check covers metadata and prerequisites. Payload integrity is unverified.")
        report_receipt(repack, jobs)
        return EXIT_OK if ready else EXIT_EXTRACT

    if args.postprocess_only:
        from .compatibility import profile_id
        from .native import run
        from .postprocess import finish_postprocessing, postprocess_plan

        try:
            if not out.is_dir():
                raise ArchiveError(f"missing extracted output directory: {out}")
            setup_id = profile_id(repack.setup)
            infos = [inspect_archive(job.archive, file_records=True) for job in jobs]
            paths = [entry.path for info in infos for block in info.blocks for entry in block.files]
            if postprocess_plan(setup_id, paths) is None:
                raise ArchiveError("POSTPROCESS_UNSUPPORTED no reconstruction profile")
            manifest = finish_postprocessing(
                out, repack.setup, setup_id, paths, run, progress.log, progress=progress,
                language=args.language,
            )
        except (ArchiveError, OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_EXTRACT
        status = clean_output(repack, args, cfg, out, manifest) if args.cleanup else EXIT_OK
        return export_step(args, out, progress, repack, jobs, manifest) if status == EXIT_OK else status

    # --- compatibility, before reading whole archives ---
    if not (args.verify_only or args.inspect_archives):
        print(f"fitunpack {__version__}", flush=True)
    if not (args.verify_only or args.inspect_archives or args.external):
        message = preflight_step(jobs, repack.setup, out, args)
        if message:
            if not args.skip_verify:
                print(unverified(
                    repack.checksum_files, "checksum check not started, stopped at the compatibility check",
                    "use --verify-only to run it",
                ))
                report_receipt(repack, jobs)
            print(f"error: {message}", file=sys.stderr)
            return EXIT_EXTRACT

    # --- integrity ---
    if args.skip_verify:
        print(unverified(repack.checksum_files, "disabled by --skip-verify"))
    elif not repack.checksum_files:
        print(unverified(False, ""), flush=True)
        if args.verify_only:
            print("error: no checksum list found", file=sys.stderr)
            return EXIT_VERIFY
        if not sys.stdin.isatty():
            print("error: no checksum list found; pass --skip-verify to continue", file=sys.stderr)
            return EXIT_VERIFY
        print("warning: no checksum list found", file=sys.stderr)
        try:
            answer = input("Continue without archive checksum verification? [y/N, Ctrl+C to cancel] ")
        except EOFError:
            return EXIT_VERIFY
        if answer.strip().lower() not in ("y", "yes"):
            return EXIT_VERIFY
    else:
        names = {j.archive.name for j in jobs}
        print("verifying archives...")
        results = verify(
            repack.root,
            repack.checksum_files,
            threads=args.threads or cfg.get("threads", 4),
            only=names,
            progress=not args.no_progress,
            reuse=args.reuse_verification,
        )
        bad = [r for r in results if not r.ok]
        checked = {r.name.lower() for r in results}
        unlisted = [n for n in names if n.lower() not in checked]
        for r in bad:
            print(f"  FAIL {r.name}: {r.detail}")
        for n in unlisted:
            print(f"  warning: {n} has no checksum entry")
        print(f"  {len(results) - len(bad)}/{len(results)} OK")
        if bad:
            print(f"{Integrity.FAILED} {len(bad)} of {len(results)} archives")
            print(
                "verification failed; not extracting (re-download the failed files)",
                file=sys.stderr,
            )
            return EXIT_VERIFY
        cached = [r for r in results if r.cached]
        if cached:
            print(
                f"{Integrity.CACHED} {len(cached)} of {len(names)} archives, not read again: "
                f"unchanged since {min(r.cached for r in cached)}"
            )
        if unlisted:
            print(
                f"ARCHIVE_UNVERIFIED {Integrity.MANIFEST_MISSING}: {len(unlisted)} of {len(names)} "
                f"archives have no entry in {', '.join(c.name for c in repack.checksum_files)}"
            )
        elif len(cached) < len(names):
            print(f"{Integrity.VERIFIED} {len(names) - len(cached)} archive checksum checks")
    if args.verify_only:
        return EXIT_OK
    if args.inspect_archives:
        for job in jobs:
            try:
                info = inspect_archive(job.archive)
            except (ArchiveError, OSError) as error:
                print(f"error: {job.archive.name}: {error}", file=sys.stderr)
                return EXIT_EXTRACT
            print(
                f"{job.archive.name}: metadata CRC polynomial 0x{info.polynomial:08x}"
            )
            for block in info.blocks:
                print(
                    f"  {block.entries} entries; {block.packed_size} packed bytes; {block.method}"
                )
        print(
            "Metadata checks passed. Payloads were not decoded or verified; "
            "this does not establish extraction support."
        )
        return EXIT_OK

    # --- tools & disk ---
    from .compatibility import find_farc

    farc = find_farc(pinned=args.auto) if args.farc or args.auto else None
    if args.farc and not farc:
        print("error: --farc requires native 'farc' on PATH or FITUNPACK_FARC", file=sys.stderr)
        return EXIT_USAGE
    use_native = not args.external
    tool = (
        "built-in native"
        if use_native
        else find_tool("FITUNPACK_UNARC", ["unarc", "arc"])
    )
    if not tool:
        print(
            "error: --external requires native 'unarc' or 'arc' on PATH, or FITUNPACK_UNARC. "
            "Windows tools/Wine fallback are disabled.",
            file=sys.stderr,
        )
        return EXIT_USAGE
    out.mkdir(parents=True, exist_ok=True)
    if args.external:
        try:
            external_estimate(jobs, out, repack.setup)
        except SpaceError as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_USAGE

    print(f"extracting to {out} using {'automatic selection' if args.auto else farc or tool}")
    try:
        manifest = extract(
            jobs,
            out,
            tool,
            resume=not args.no_resume,
            tools_dir=args.tools_dir,
            setup=repack.setup,
            farc=farc,
            automatic=args.auto,
            ram_limit_mb=args.farc_ram_limit_mb,
            keep_intermediate=args.keep_intermediate,
            progress=progress,
            work_dir=args.work_root,
            threads=args.threads,
            language=args.language,
        )
    except (ToolMissing, SpaceError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    except ExtractError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_EXTRACT
    if args.external:
        from .compatibility import profile_id
        from .native import run
        from .postprocess import finish_postprocessing

        print("EXTRACTION_COMPLETED external decoder finished")
        paths = (path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file())
        try:
            manifest = finish_postprocessing(
                out, repack.setup, profile_id(repack.setup), paths, run, progress.log,
                progress=progress, language=args.language,
            )
        except (ArchiveError, OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_EXTRACT
    if args.cleanup:
        status = clean_output(repack, args, cfg, out, manifest)
        if status != EXIT_OK:
            return status
    status = export_step(args, out, progress, repack, jobs, manifest)
    if status != EXIT_OK:
        return status
    if (
        args.add_to_steam
        if args.add_to_steam is not None
        else cfg.get("add_to_steam", False)
    ):
        return steam_step(out, args, cfg)
    return EXIT_OK


def report_receipt(repack, jobs):
    """Mention an earlier checksum pass that still describes every archive."""
    when = previous(repack.root, repack.checksum_files, [job.archive.name for job in jobs])
    if when:
        print(f"{Integrity.CACHED} all archives, not read now: unchanged since {when}")


def codec_report_step(folder) -> int:
    from .compatibility import methods
    from .variants import codec_report

    declared = None
    if folder:
        try:
            archives = scan(folder).all_bins
            if not archives:
                raise ArchiveError(f"no fg-*.bin data files found in {folder}")
            declared = [
                method for path in archives
                for _, _, _, method in methods(inspect_archive(path, file_records=True))
            ]
        except (ArchiveError, OSError) as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_USAGE
    print("\n".join(codec_report(declared)))
    return EXIT_OK


def installer_step(args) -> int:
    """Static reports about setup.exe and the installed decoders. Writes no output tree."""
    from . import components

    reports, lines = {"schema": 1}, []
    try:
        if args.inspect_installer or args.component_report:
            setup = Path(args.folder).expanduser()
            if setup.is_dir():
                setup = scan(setup).setup
            if setup is None or not setup.is_file():
                raise ArchiveError(f"no setup.exe found in {args.folder}")
            inventory = components.inspect_installer(setup)
            reports["installer"] = components.as_dict(inventory)
            if args.inspect_installer:
                lines += components.inventory_lines(inventory) + [""]
            if args.component_report:
                lines += components.component_lines(inventory) + [""]
        if args.backend_report:
            reports["backends"] = components.backends()
            lines += components.backend_lines() + [""]
        if args.report_json != "-":
            print("\n".join(lines[:-1]))
        if args.report_json:
            components.write_json(reports, args.report_json)
    except (ArchiveError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


def preflight_step(jobs, setup, out, args):
    """Return why no decoder can read the archives, or None to continue."""
    from .compatibility import find_farc, preflight
    from .native import has_saved_work, pinned_farc

    if has_saved_work(out, args.work_root):
        return None  # Completed archives need no decoder. The extraction plan knows which.
    farc = find_farc(pinned=args.auto) if args.farc or args.auto else None
    if args.farc and not (farc and pinned_farc(farc)):
        return None
    try:
        archives = [(job.archive, inspect_archive(job.archive, file_records=True)) for job in jobs]
        return preflight(archives, setup, farc=farc, automatic=args.auto)
    except (ArchiveError, OSError):
        return None  # Damaged input: the checksum check gives the better diagnosis.


def planned_jobs(repack, args, cfg):
    jobs, how = plan_jobs(
        repack.root,
        None if args.inspect_archives else repack.setup,
        repack.bins,
        repack.selective,
        args.select,
    )
    if not args.output and not cfg.get("output_dir") and repack.setup is None:
        jobs = [replace(job, subdir=job.subdir or job.archive.stem) for job in jobs]
    return jobs, how


def external_estimate(jobs, out, setup):
    """Check space for an external decoder, which may read unknown archive variants."""
    from .compatibility import profile_id

    try:
        infos = {job.archive: inspect_archive(job.archive, file_records=True) for job in jobs}
    except (ArchiveError, OSError):
        size = sum(job.archive.stat().st_size for job in jobs)
        print("disk space: output size unknown; checking the archive size only")
        estimate = Estimate(out, size, size, False, True)
    else:
        estimate = estimate_space(
            jobs, infos, out, profile_id(setup), dict.fromkeys(infos, "external"),
            keep_intermediate=False, links=True,
        )
        estimate.report(print)
    estimate.require()


def clean_output(repack, args, cfg, out, manifest) -> int:
    """Report or delete the intermediates of an output whose manifest is verified."""
    from .cleanup import apply_plan, plan_cleanup, report_plan
    from .compatibility import profile_id

    if not manifest:
        print("CLEANUP_BLOCKED no installer manifest was verified; nothing was removed")
        return EXIT_EXTRACT
    try:
        jobs, _ = planned_jobs(repack, args, cfg)
        infos = {job.archive: inspect_archive(job.archive, file_records=True) for job in jobs}
        plan = plan_cleanup(out, jobs, infos, profile_id(repack.setup), manifest, args.work_root)
        report_plan(plan, print, dry_run=args.cleanup_dry_run)
        if not args.cleanup_dry_run:
            apply_plan(plan, print)
    except (ArchiveError, OSError) as error:
        print(f"error: cleanup stopped: {error}", file=sys.stderr)
        return EXIT_EXTRACT
    return EXIT_OK


def reconstruction_only(out, setup, jobs, manifest):
    """Published files that a reconstruction consumed and the installer does not list."""
    from .compatibility import profile_id
    from .postprocess import reconstruction_inputs

    setup_id, final = profile_id(setup), {name.lower() for name in manifest or ()}
    found = []
    for job in jobs:
        try:
            info = inspect_archive(job.archive, file_records=True)
        except (ArchiveError, OSError):
            continue  # Only an external decoder reads this variant; no profile covers it.
        names = [entry.path for block in info.blocks for entry in block.files if not entry.is_directory]
        for name in reconstruction_inputs(setup_id, names):
            path = out / job.subdir / name
            if path.relative_to(out).as_posix().lower() not in final:
                found.append(path)
    return found


def export_step(args, out, progress, repack, jobs, manifest) -> int:
    """Run the optional container export on an extracted output."""
    if not args.export_nsp:
        return EXIT_OK
    from .pfs0_export import Pfs0Error, export

    try:
        export(
            out, source=args.export_source, include=args.export_include,
            manifest=args.export_manifest, output=args.export_output,
            overwrite=args.export_overwrite, progress=progress, sources=source_files(repack),
            intermediates=reconstruction_only(out, repack.setup, jobs, manifest),
        )
    except (Pfs0Error, OSError) as error:
        print(f"PFS0_EXPORT_FAILED {error}", file=sys.stderr)
        return EXIT_EXTRACT
    return EXIT_OK


def default_output(repack_root: Path, args, cfg: dict) -> Path:
    """<output_dir or /mnt/d/Games>/<cleaned game name>, e.g. /mnt/d/Games/Cool Game."""
    base = Path(cfg.get("output_dir") or "/mnt/d/Games").expanduser()
    name = (args.name or steam.clean_name(repack_root.name)).replace(
        "/", "-"
    ).strip() or "game"
    return (base / name).resolve()


def steam_step(game_dir: Path, args, cfg: dict) -> int:
    if not game_dir.is_dir():
        print(f"error: {game_dir} is not a directory", file=sys.stderr)
        return EXIT_USAGE
    proton = args.proton or cfg.get("proton")
    try:
        r = steam.add_game(
            game_dir,
            name=args.name,
            exe=args.exe,
            icon=args.icon,
            proton=proton,
            steam_dir=args.steam_dir or cfg.get("steam_dir"),
            user=args.steam_user or cfg.get("steam_user"),
        )
    except steam.SteamError as e:
        print(f"steam: {e}", file=sys.stderr)
        print(
            "steam: the game itself was extracted fine; fix the above and run "
            f"'fitunpack --steam-only {game_dir}'.",
            file=sys.stderr,
        )
        return EXIT_STEAM
    print(f"steam: {r['action']} shortcut '{r['name']}'")
    print(f"  exe:  {r['exe']}")
    print(
        f"  icon: {r['icon'] or 'none found (install icoutils to extract one from the exe)'}"
    )
    if (
        not proton
        and str(r["exe"]).lower().endswith(".exe")
        and sys.platform.startswith("linux")
    ):
        print(
            "  note: this is a Windows exe; set a Proton version in the game's Steam properties "
            "(Compatibility) or pass --proton."
        )
    print("  start Steam to see it in your library.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
