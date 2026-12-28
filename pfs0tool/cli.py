"""Standalone command line: results on stdout, progress and errors on stderr."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
import select
import signal
import sys
import threading

from . import __version__
from .writer import create, preflight, required_space
from .errors import (
    Cancelled, FormatError, ManifestError, Pfs0Error, UsageError, VerificationError,
)
from .extraction import extract
from .lifecycle import Control
from .plan import SYMLINK_POLICIES, plan_create
from .reader import Container
from .render import MODES, make_renderer
from .resources import format_size, free_space, parse_size
from .verification import MANIFEST, PAYLOAD, verify

EXIT_OK, EXIT_INVALID, EXIT_USAGE, EXIT_FAILED = 0, 1, 2, 3
HINTS = {
    "create": "stopped; partial data is kept, repeat the command with --resume",
    "extract": "stopped; finished files are kept, repeat the command with --resume",
}


def _size(text):
    try:
        return parse_size(text)
    except UsageError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _milliseconds(text):
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value / 1000


def build_parser():
    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--json", action="store_true", help="print the result as one JSON object")
    output.add_argument("--quiet", action="store_true", help="print only errors")
    output.add_argument("--verbose", action="store_true", help="print offsets and file lists")

    running = argparse.ArgumentParser(add_help=False)
    running.add_argument("--buffer-size", type=_size, metavar="SIZE", help="256KiB to 64MiB (default 8MiB)")
    running.add_argument(
        "--memory-limit", type=_size, metavar="SIZE",
        help="memory budget; the buffer shrinks to respect it",
    )
    running.add_argument("--interactive-pause", action="store_true", help="P pauses and resumes")
    running.add_argument("--progress", choices=MODES, default="auto")
    running.add_argument("--progress-interval", type=_milliseconds, metavar="MS")

    parser = argparse.ArgumentParser(
        prog="pfs0-tool",
        description="Create, inspect, verify and extract PFS0 containers. Payloads are opaque bytes.",
    )
    parser.add_argument("--version", action="version", version=f"pfs0-tool {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("create", parents=[running, output], help="create a container")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--input-dir", metavar="PATH", help="pack the files of a directory, sorted by name")
    source.add_argument("--input", action="append", metavar="PATH", help="pack this file (repeatable, keeps order)")
    source.add_argument("--manifest", metavar="PATH", help="pack the files listed in a manifest")
    p.add_argument("--base-dir", metavar="PATH", help="resolve manifest sources here (default: next to it)")
    p.add_argument("--output", required=True, metavar="PATH")
    p.add_argument("--include", action="append", default=[], metavar="PATTERN")
    p.add_argument("--exclude", action="append", default=[], metavar="PATTERN")
    p.add_argument("--recursive", action="store_true", help="scan subdirectories; names stay flat")
    p.add_argument("--symlinks", choices=SYMLINK_POLICIES, default="reject")
    p.add_argument("--dry-run", action="store_true", help="show the plan without writing")
    partial = p.add_mutually_exclusive_group()
    partial.add_argument("--resume", action="store_true", help="continue from a checkpoint when there is one")
    partial.add_argument("--discard-partial", action="store_true", help="delete partial data and start again")
    p.add_argument("--overwrite", action="store_true", help="replace an existing output")
    p.add_argument("--write-sha256", action="store_true", help="also write OUTPUT.sha256")
    p.add_argument("--write-manifest", action="store_true", help="also write OUTPUT.manifest.json")

    p = commands.add_parser("verify", parents=[running, output], help="verify a container")
    p.add_argument("container")
    p.add_argument("--manifest", metavar="PATH", help="compare names, sizes and SHA-256")

    p = commands.add_parser("extract", parents=[running, output], help="extract the payloads")
    p.add_argument("container")
    p.add_argument("--output-dir", required=True, metavar="PATH")
    p.add_argument("--dry-run", action="store_true", help="check the destination without writing")
    p.add_argument("--resume", action="store_true", help="keep files that already match")
    p.add_argument("--overwrite", action="store_true", help="replace existing files")

    for name, text in (("list", "list the entries"), ("info", "show the structure")):
        p = commands.add_parser(name, parents=[output], help=text)
        p.add_argument("container")
    return parser


@contextmanager
def _signals(control, received):
    """Ctrl+C and termination stop at the next buffer; a second request at once."""

    def stop(signum, _frame):
        if received:
            raise KeyboardInterrupt
        received.append(int(signum))
        control.cancel()

    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                signum = getattr(signal, name)
                previous[signum] = signal.signal(signum, stop)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


@contextmanager
def _keyboard(control, enabled):
    """Toggle the pause with P while the operation runs."""
    if not enabled:
        yield
        return
    import termios
    import tty

    terminal = sys.stdin.fileno()
    saved = termios.tcgetattr(terminal)
    done = threading.Event()

    def listen():
        while not done.is_set():
            if not select.select([terminal], [], [], 0.2)[0]:
                continue
            try:
                keys = os.read(terminal, 64)
            except OSError:
                keys = b""
            if not keys:  # A closed terminal could never resume a pause.
                control.cancel()
                return
            for _ in range(keys.lower().count(b"p")):
                control.toggle()

    thread = threading.Thread(target=listen, daemon=True)
    try:
        tty.setcbreak(terminal)
        print("P to pause or resume. Ctrl+C to cancel.", file=sys.stderr, flush=True)
        thread.start()
        yield
    finally:
        done.set()
        if thread.ident:
            thread.join()
        try:
            termios.tcsetattr(terminal, termios.TCSANOW, saved)
        except termios.error:
            pass


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    mode = getattr(args, "progress", "none")
    if mode == "auto" and (args.json or args.quiet):
        mode = "none"
    pause = getattr(args, "interactive_pause", False)
    if pause and (not sys.stdin.isatty() or os.name != "posix"):
        parser.error("--interactive-pause requires an interactive POSIX terminal")
    if pause and mode == "json":
        parser.error("--interactive-pause prints hints and cannot be used with --progress json")
    renderer, interval = make_renderer(mode, sys.stderr)
    options = {}
    if renderer:
        options = {"on_event": renderer, "progress_interval": args.progress_interval or interval}
    control, received = Control(), []
    try:
        with _signals(control, received), _keyboard(control, pause):
            try:
                return _COMMANDS[args.command](args, control, options)
            finally:
                if renderer:
                    renderer.close()
    except (Cancelled, KeyboardInterrupt):
        _report(args, mode, renderer, "INTERRUPTED", HINTS.get(args.command, "stopped"))
        return 128 + (received[0] if received else signal.SIGINT)
    except (Pfs0Error, OSError) as error:
        _report(args, mode, renderer, "FAILED", str(error) or type(error).__name__)
        if isinstance(error, UsageError):
            return EXIT_USAGE
        if isinstance(error, (FormatError, ManifestError, VerificationError)):
            return EXIT_INVALID
        return EXIT_FAILED


def _report(args, mode, renderer, state, message):
    if mode == "json":
        renderer({
            "schema_version": 1, "event": "state", "operation": args.command,
            "state": state, "message": message,
        })
    else:
        print(f"{'error: ' if state == 'FAILED' else ''}{state}: {message}", file=sys.stderr)
    if args.json:
        _print_json({"operation": args.command, "status": state, "message": message})


def _print_json(document):
    print(json.dumps({"schema_version": 1, **document}), flush=True)


def _create(args, control, options):
    plan = plan_create(
        args.output, input_dir=args.input_dir, inputs=args.input, manifest=args.manifest,
        base_dir=args.base_dir, include=args.include, exclude=args.exclude,
        recursive=args.recursive, symlinks=args.symlinks,
    )
    extras = {"write_sha256": args.write_sha256, "write_manifest": args.write_manifest}
    size = plan.layout.container_size
    document = {
        "operation": "create",
        "output": str(plan.paths.output),
        "files": [
            {"source": f.source_path, "name": f.container_name, "size": f.file_size,
             "offset": f.container_offset}
            for f in plan.files
        ],
        "skipped": plan.skipped,
        "payload_size": plan.layout.payload_size,
        "metadata_size": len(plan.layout.metadata),
        "container_size": size,
        "available_space": free_space(plan.paths.output),
        "required_space": required_space(plan),
    }
    human = not (args.json or args.quiet)
    if human:
        _print_plan(plan, document, details=args.verbose or args.dry_run)
    if args.dry_run:
        preflight(plan, overwrite=args.overwrite, resume=args.resume, **extras)
        if args.json:
            _print_json({**document, "status": "PLAN_COMPLETED"})
        elif human:
            print("\nDisk space check: PASS\nDry run: nothing was written")
        return EXIT_OK
    result = create(
        plan, resume=args.resume, overwrite=args.overwrite, discard_partial=args.discard_partial,
        buffer_size=args.buffer_size, memory_limit=args.memory_limit, control=control,
        **extras, **options,
    )
    if args.json:
        _print_json({
            **document, "status": "VERIFIED", "files": result.files, "verified": result.verified,
            "container_sha256": result.container_sha256, "resumed_bytes": result.resumed_bytes,
            "companions": result.companions, "content_authenticity": "NOT_VALIDATED",
        })
    elif human:
        print("\nPFS0 EXPORT VERIFIED\n")
        print(f"Output: {result.path}\nFiles:  {len(result.files)}\nSize:   {format_size(size)}\n")
        print("Structure:       PASS\nPayload hashes:  PASS\nPublication:     PASS")
        print(f"Source manifest: {'PASS' if MANIFEST in result.verified else 'NOT CHECKED'}")
        print("Progress:        100.00%\n")
        print("\n".join(result.verified))
        print("\nContent authenticity: NOT VALIDATED")
    return EXIT_OK


def _print_plan(plan, document, *, details):
    print("PFS0 CREATION PLAN\n")
    rows = [
        ("Files", len(plan.files)),
        ("Payload size", format_size(document["payload_size"])),
        ("Metadata", format_size(document["metadata_size"])),
        ("Expected output", format_size(document["container_size"])),
        ("Available space", format_size(document["available_space"])),
        ("Required space", format_size(document["required_space"])),
    ]
    if plan.skipped:
        rows.append(("Not selected", len(plan.skipped)))
    for label, value in rows:
        print(f"{label + ':':<18}{value}")
    if details:
        for file in plan.files:
            print(f"  {file.container_offset:>14} {file.file_size:>14}  {file.container_name}")
        for name in plan.skipped:
            print(f"  not selected: {name!r}")
    sys.stdout.flush()


def _verify(args, control, options):
    result = verify(
        args.container, manifest=args.manifest, buffer_size=args.buffer_size,
        memory_limit=args.memory_limit, control=control, **options,
    )
    if args.json:
        _print_json({
            "operation": "verify", "status": "COMPLETED", "path": result.path,
            "container_size": result.container_size, "files": result.files,
            "verified": result.verified, "warnings": result.warnings,
            "content_authenticity": "NOT_VALIDATED",
        })
    elif not args.quiet:
        for file in result.files:
            print(f"{file['sha256']}  {file['name']}")
        for warning in result.warnings:
            print(f"warning: {warning}")
        print("\n".join(result.verified))
        if PAYLOAD not in result.verified:
            print("Payload hashes: computed, no complete reference to compare with")
        print("Content authenticity: NOT VALIDATED")
    return EXIT_OK


def _extract(args, control, options):
    result = extract(
        args.container, args.output_dir, overwrite=args.overwrite, resume=args.resume,
        dry_run=args.dry_run, buffer_size=args.buffer_size, memory_limit=args.memory_limit,
        control=control, **options,
    )
    if args.json:
        _print_json({
            "operation": "extract", "status": "PLAN_COMPLETED" if args.dry_run else "VERIFIED",
            "output_dir": result.output_dir, "files": result.files,
            "already_present": result.skipped,
        })
    elif not args.quiet:
        for file in result.files:
            print(f"{file['size']:>14}  {file['name']}")
        if args.dry_run:
            print("Dry run: nothing was written")
        else:
            print(f"PFS0 EXTRACT VERIFIED: {len(result.files)} files in {result.output_dir}")
    return EXIT_OK


def _list(args, _control, _options):
    with Container(args.container) as container:
        entries = container.entries
    if args.json:
        _print_json({
            "operation": "list", "status": "COMPLETED",
            "files": [{"name": e.name, "offset": e.offset, "size": e.size} for e in entries],
        })
    elif not args.quiet:
        for entry in entries:
            prefix = f"{entry.offset:>14} " if args.verbose else ""
            print(f"{prefix}{entry.size:>14}  {entry.name}")
    return EXIT_OK


def _info(args, _control, _options):
    with Container(args.container) as container:
        document = {
            "path": container.path, "format": "PFS0", "container_size": container.size,
            "files": len(container.entries), "metadata_size": container.metadata_size,
            "string_table_size": container.string_table_size,
            "payload_size": sum(entry.size for entry in container.entries),
            "unreferenced_bytes": container.unreferenced_bytes, "warnings": container.warnings,
        }
    if args.json:
        _print_json({"operation": "info", "status": "COMPLETED", **document})
    elif not args.quiet:
        warnings = document.pop("warnings")
        for key, value in document.items():
            print(f"{key.replace('_', ' ') + ':':<20}{value}")
        for warning in warnings:
            print(f"warning: {warning}")
    return EXIT_OK


_COMMANDS = {
    "create": _create, "verify": _verify, "extract": _extract, "list": _list, "info": _info,
}


if __name__ == "__main__":
    sys.exit(main())
