#!/usr/bin/env python3
"""Check staged or outgoing Git blobs before publishing source code."""

import argparse
import re
import subprocess
import sys
from pathlib import PurePosixPath


LIMIT = 1 << 20
PRIVATE_DIRS = {"mnt", ".aws", ".ssh", ".fitunpack-native", ".local-decoders", ".verified-archives"}
PRIVATE_SUFFIXES = {".exe", ".dll", ".nsp", ".nsz", ".xci", ".xcz", ".nca", ".keys", ".pfx", ".p12"}
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    rb"|\bgh[pousr]_[A-Za-z0-9]{36,}\b"
    rb"|\bgithub_pat_[A-Za-z0-9_]{40,}\b"
)


def git(*args):
    return subprocess.check_output(["git", *args])


def changes(*command):
    raw = git(*command, "--raw", "--no-abbrev", "--no-renames", "--diff-filter=AMT", "-z")
    fields = iter(raw.rstrip(b"\0").split(b"\0")) if raw else iter(())
    for metadata, path in zip(fields, fields):
        prefix = metadata.split()
        yield path.decode("utf-8", "surrogateescape"), prefix[3].decode()


def commits(base, tip):
    if base and base.strip("0"):
        return git("rev-list", f"{base}..{tip}").decode().splitlines()
    return git("rev-list", tip).decode().splitlines()


def blocked_path(path):
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (
        any(part in PRIVATE_DIRS for part in parts)
        or PurePosixPath(name).suffix in PRIVATE_SUFFIXES
        or name == ".env"
        or (name.startswith(".env.") and name not in {".env.example", ".env.sample", ".env.template"})
        or (name.startswith("fg-") and name.endswith(".bin"))
    )


def audit(entries):
    ok = True
    for path, oid in dict.fromkeys(entries):
        reason = None
        if blocked_path(path):
            reason = "local data, executable helper or credential file"
        elif git("cat-file", "-t", oid).strip() != b"blob":
            reason = "non-file entry"
        elif int(git("cat-file", "-s", oid)) > LIMIT:
            reason = "blob exceeds 1 MiB"
        elif SECRET.search(git("cat-file", "blob", oid)):
            reason = "possible credential"
        if reason:
            print(f"content gate: {path!r}: {reason}", file=sys.stderr)
            ok = False
    return ok


def outgoing(remote, updates):
    tips, revisions = set(), set()
    for update in updates:
        _, local, _, previous = update.split()
        if not local.strip("0"):
            continue
        tips.add(local)
        if previous.strip("0"):
            # A server may advertise an old object we have not fetched yet.
            if subprocess.run(
                ["git", "cat-file", "-e", previous], stderr=subprocess.DEVNULL, check=False,
            ).returncode:
                raise ValueError(f"fetch {remote!r} before pushing so the outgoing range can be checked")
            revisions.update(commits(previous, local))
        else:
            revisions.update(git("rev-list", local, "--not", f"--remotes={remote}").decode().splitlines())
    return tips, revisions


def history(revisions):
    for revision in revisions:
        yield from changes("diff-tree", "--no-commit-id", "--root", "-m", "-r", revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--range", nargs=2, metavar=("BASE", "TIP"))
    mode.add_argument("--push", metavar="REMOTE", help="read Git's pre-push updates from standard input")
    args = parser.parse_args()
    try:
        if args.staged:
            return 0 if audit(changes("diff", "--cached")) else 1
        if args.range:
            return 0 if audit(history(commits(*args.range))) else 1
        tips, revisions = outgoing(args.push, sys.stdin)
        if audit(history(revisions)):
            for tip in sorted(tips):
                print(tip)
            return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"content gate: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
