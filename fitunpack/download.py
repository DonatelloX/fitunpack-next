"""Optional adapter for a locally installed Easy Downloader checkout."""

import argparse
import fcntl
import hashlib
from pathlib import Path
import subprocess
import sys

UPSTREAM = "https://github.com/JoyNath1337/Fitgirl-Easy-Downloader"
DEFAULT_CHECKOUT = Path.home() / ".local/share/fitunpack/easy-downloader"


def update(checkout):
    git = ["git", "-C", str(checkout)]
    origin = subprocess.check_output([*git, "config", "--get", "remote.origin.url"], text=True).strip()
    if origin.rstrip("/").removesuffix(".git") != UPSTREAM:
        raise ValueError(f"origin must point to {UPSTREAM}")
    branch = subprocess.check_output([*git, "branch", "--show-current"], text=True).strip()
    if branch != "main":
        raise ValueError("the Easy Downloader checkout must be on main to update")
    subprocess.run([*git, "pull", "--ff-only", "origin", "main"], check=True)
    subprocess.run([*git, "log", "-1", "--format=Easy Downloader %h %s"], check=True)


def run(checkout, links, output):
    script = checkout / "main.py"
    python = checkout / ".venv/bin/python"
    if not script.is_file() or not python.is_file():
        raise ValueError(f"install Easy Downloader and its .venv in {checkout}")

    source = links.read_text(encoding="utf-8")
    if not source.strip():
        raise ValueError("the links file is empty")

    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    job = output / ".fitunpack-download" / digest
    job.mkdir(parents=True, exist_ok=True)
    queue = job / "input.txt"
    downloads = job / "downloads"
    with (job / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("a download with this links file is already running") from error

        if not queue.exists():
            staging = queue.with_suffix(".tmp")
            staging.write_text(source, encoding="utf-8")
            staging.replace(queue)
        if queue.read_text(encoding="utf-8").strip():
            subprocess.run([str(python), str(script)], cwd=job, check=True)
        if queue.read_text(encoding="utf-8").strip():
            raise ValueError(f"download incomplete; rerun the same command to resume in {job}")
        print(f"Easy Downloader output: {downloads}")


def main(argv):
    parser = argparse.ArgumentParser(prog="fitunpack download", description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--links", type=Path, help="text file with one link per line")
    mode.add_argument("--update", action="store_true", help="fast-forward to upstream main")
    parser.add_argument("--checkout", type=Path, default=DEFAULT_CHECKOUT,
                        help=f"Easy Downloader checkout (default: {DEFAULT_CHECKOUT})")
    parser.add_argument("-o", "--output", type=Path, help="download workspace")
    args = parser.parse_args(argv)
    if args.update and args.output is not None:
        parser.error("--output requires --links")
    if args.links is not None and args.output is None:
        parser.error("--links requires --output")
    checkout = args.checkout.expanduser().resolve()
    try:
        if not checkout.is_dir():
            raise ValueError(f"Easy Downloader checkout does not exist: {checkout}")
        if args.update:
            update(checkout)
        else:
            run(checkout, args.links.expanduser(), args.output.expanduser().resolve())
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"fitunpack download: {error}", file=sys.stderr)
        return 1
    return 0
