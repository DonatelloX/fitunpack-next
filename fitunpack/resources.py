"""One memory limit for this process and every worker, through a cgroup v2 scope."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

MINIMUM_MB = 256
SCOPE_VARIABLE = "FITUNPACK_MEMORY_SCOPE"


class ResourceError(RuntimeError):
    pass


def in_scope():
    return os.environ.get(SCOPE_VARIABLE) == "1"


def scope_command(limit_mb):
    # Reclaim starts below the hard limit, so cached file pages go first. A
    # worker that still exceeds it is killed alone and reported as a failure.
    return [
        "systemd-run", "--user", "--scope", "--quiet", "--collect",
        "-p", f"MemoryHigh={limit_mb * 95 // 100}M", "-p", f"MemoryMax={limit_mb}M",
        "-p", "MemorySwapMax=0", "-p", "OOMPolicy=continue",
    ]


def enter_scope(limit_mb, arguments):
    """Replace this process by the same command inside a limited scope."""
    command = scope_command(limit_mb)
    if not shutil.which(command[0]):
        raise ResourceError("--ram-limit-mb requires systemd-run")
    try:
        # A probe, because a failure after exec could not be explained.
        subprocess.run(
            [*command, "true"], check=True, timeout=30,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        detail = (getattr(error, "stderr", None) or str(error)).strip()
        raise ResourceError(f"--ram-limit-mb needs a systemd user session: {detail}") from error
    sys.stdout.flush()
    sys.stderr.flush()
    os.execvpe(
        command[0], [*command, sys.executable, "-u", "-m", "fitunpack", *arguments],
        {**os.environ, SCOPE_VARIABLE: "1"},
    )


def report_scope(log):
    """Report the memory peak of the scope and any worker killed by its limit."""
    if not in_scope():
        return
    try:
        relative = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
        folder = Path("/sys/fs/cgroup") / relative.lstrip("/")
        peak = int((folder / "memory.peak").read_text())
        events = dict(line.split() for line in (folder / "memory.events").read_text().splitlines())
    except (OSError, ValueError, IndexError):
        return
    log(f"memory peak including file cache: {peak / (1 << 20):.0f} MiB")
    if int(events.get("oom_kill", 0)):
        log("a worker was stopped by --ram-limit-mb; raise the limit and run the command again")
