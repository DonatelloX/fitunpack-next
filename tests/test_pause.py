import os
import pty
import select
import signal
import subprocess
import sys
import time

import pytest

from fitunpack.cli import main


def wait_for(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("timed out waiting for interactive process")
        time.sleep(0.02)


def test_pause_requires_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit) as error:
        main([".", "--interactive-pause"])
    assert error.value.code == 2
    assert "requires an interactive Linux terminal" in capsys.readouterr().err


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux process-group suspension")
def test_pause_and_resume_stop_the_worker_as_well(tmp_path):
    terminal, console = pty.openpty()
    heartbeat = tmp_path / "heartbeat"
    ticks = """
import sys, time
with open(sys.argv[1], 'ab', buffering=0) as stream:
    while True:
        stream.write(b'x')
        time.sleep(0.02)
"""
    command = [
        sys.executable, "-c",
        "import subprocess, sys; raise SystemExit(subprocess.call(sys.argv[1:]))",
        sys.executable, "-c", ticks, str(heartbeat),
    ]
    parent = subprocess.Popen(
        [
            sys.executable, "-c",
            "from fitunpack.pause import supervise; import sys; raise SystemExit(supervise(sys.argv[1:]))",
            *command,
        ],
        stdin=console, stdout=console, stderr=console,
    )
    os.close(console)
    messages = bytearray()

    def received(message, count=1):
        if select.select([terminal], [], [], 0.02)[0]:
            messages.extend(os.read(terminal, 4096))
        return messages.count(message) >= count

    try:
        wait_for(lambda: received(b"P to pause or resume"))
        wait_for(lambda: heartbeat.exists() and heartbeat.stat().st_size >= 2)
        os.write(terminal, b"p")
        wait_for(lambda: received(b"Paused"))
        time.sleep(0.1)
        size = heartbeat.stat().st_size
        time.sleep(0.2)
        assert heartbeat.stat().st_size == size

        os.write(terminal, b"P")
        wait_for(lambda: received(b"Resumed"))
        wait_for(lambda: heartbeat.stat().st_size > size)
        os.write(terminal, b"p")
        wait_for(lambda: received(b"Paused", count=2))
        parent.send_signal(signal.SIGTERM)
        assert parent.wait(timeout=5) == 128 + signal.SIGTERM
    finally:
        if parent.poll() is None:
            parent.terminate()
            parent.wait(timeout=5)
        os.close(terminal)
