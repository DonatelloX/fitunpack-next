"""Child processes with time limits that ignore suspended periods."""

import subprocess
from time import monotonic

POLL_SECONDS = 1.0


def run_active(command, *, timeout=None, **options):
    """Run a command and stop it after ``timeout`` seconds of active time.

    A pause stops this process together with its child, so a long gap between
    two polls is a suspension and counts as a single poll interval.
    """
    process = subprocess.Popen(command, **options)
    active, last = 0.0, monotonic()
    try:
        while True:
            try:
                code = process.wait(timeout=POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                now = monotonic()
                active += min(now - last, 2 * POLL_SECONDS)
                last = now
                if timeout is not None and active >= timeout:
                    raise subprocess.TimeoutExpired(command, timeout) from None
    except BaseException:
        process.kill()
        process.wait()
        raise
    if code:
        raise subprocess.CalledProcessError(code, command)
