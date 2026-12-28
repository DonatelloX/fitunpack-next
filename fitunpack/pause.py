"""Interactive suspension for a CLI process and its workers."""

import os
import select
import signal
import subprocess
import sys
import termios
import time
import tty

# Time for the group to remove its scratch after a cancellation.
GRACE_SECONDS = 10.0


def supervise(command):
    """Run the command in its own process group and toggle suspension with P."""
    terminal = sys.stdin.fileno()
    saved_terminal = termios.tcgetattr(terminal)
    paused = False
    interrupted = False
    deadline = None
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)

    def send(signum):
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            pass

    def toggle(_signum=None, _frame=None):
        nonlocal paused
        if process.poll() is None:
            send(signal.SIGCONT if paused else signal.SIGSTOP)
            paused = not paused
            status = "Paused (P to resume)" if paused else "Resumed (P to pause)"
            print(status, file=sys.stderr, flush=True)

    def forward(signum, _frame):
        nonlocal deadline, interrupted, paused
        if interrupted:
            deadline = 0.0  # A second request stops waiting.
            return
        interrupted = True
        deadline = time.monotonic() + GRACE_SECONDS
        send(signum)
        if paused:
            send(signal.SIGCONT)
            paused = False

    handlers = {}
    try:
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            handlers[signum] = signal.signal(signum, forward)
        handlers[signal.SIGTSTP] = signal.signal(signal.SIGTSTP, toggle)
        tty.setcbreak(terminal)
        print("P to pause or resume. Ctrl+C to cancel.", file=sys.stderr, flush=True)
        while process.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                send(signal.SIGKILL)
                process.wait()
                break
            readable, _, _ = select.select([terminal], [], [], 0.2)
            if readable:
                keys = os.read(terminal, 64)
                if not keys:
                    # A closed terminal cannot issue another resume.
                    forward(signal.SIGHUP, None)
                    break
                for key in keys:
                    if key in (ord("p"), ord("P")) and not interrupted:
                        toggle()
        status = process.wait()
        return status if status >= 0 else 128 - status
    finally:
        try:
            termios.tcsetattr(terminal, termios.TCSANOW, saved_terminal)
        except (OSError, termios.error):
            pass
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
        if interrupted or process.poll() is None:
            send(signal.SIGKILL)
            process.wait()
