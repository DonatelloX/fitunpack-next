"""Pause, resume and cancellation through the real CLI, once per backend."""

import os
import pty
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .test_farc import storing_control_archive
from .test_pause import wait_for

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux process groups")
RESULT = b"decoded by a slow worker"
# Writes a heartbeat until released, then produces its output.
SLOW = f"""#!{sys.executable}
import os, signal, sys, time
from pathlib import Path
signal.signal(signal.SIGINT, signal.SIG_DFL)
args = sys.argv[1:]
if "--help" in args:
    print("--no-postprocess"); raise SystemExit
state = Path(os.environ["SLOW_STATE"])
with open(state / "beat", "ab", buffering=0) as beat:
    while not (state / "release").exists():
        beat.write(b"x"); time.sleep(0.02)
if "--output" in args:
    target = Path(args[args.index("--output") + 1]) / "fixture.out"
elif args[0] == "x":
    target = Path(next(a for a in args if a.startswith("-dp"))[3:]) / "fixture.out"
else:
    target = Path(args[-1])
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes({RESULT!r})
"""
BACKENDS = {
    "--farc": ("FITUNPACK_FARC", b"storing"),
    "--native": ("FITUNPACK_DISPACK", b"dispack070"),
    "--external": ("FITUNPACK_UNARC", b"storing"),
}


class Session:
    def __init__(self, tmp_path, backend):
        self.root = tmp_path / "repack"
        self.out = tmp_path / "out"
        self.state = tmp_path / "state"
        for folder in (self.root, self.state):
            folder.mkdir(exist_ok=True)
        variable, method = BACKENDS[backend]
        (self.root / "fg-01.bin").write_bytes(storing_control_archive(b"packed", RESULT, method))
        tool = tmp_path / "slow-tool"
        tool.write_text(SLOW)
        tool.chmod(0o755)
        inno = tmp_path / "innoextract"
        inno.write_text("#!/bin/sh\nexit 0\n")
        inno.chmod(0o755)
        if backend == "--native":
            (self.root / "setup.exe").write_bytes(b"synthetic")
        self.env = {
            **os.environ, variable: str(tool), "FITUNPACK_INNOEXTRACT": str(inno),
            "SLOW_STATE": str(self.state), "PYTHONPATH": str(Path(__file__).parents[1]),
        }
        self.command = [
            sys.executable, "-m", "fitunpack", str(self.root), backend, "--skip-verify",
            "-o", str(self.out),
        ]

    @property
    def beats(self):
        beat = self.state / "beat"
        return beat.stat().st_size if beat.exists() else 0

    def start(self):
        self.terminal, console = pty.openpty()
        self.log = (self.state / "log").open("wb")
        self.process = subprocess.Popen(
            [*self.command, "--interactive-pause"], env=self.env,
            stdin=console, stdout=self.log, stderr=self.log,
        )
        os.close(console)
        wait_for(lambda: self.beats > 2)

    def press(self, key):
        os.write(self.terminal, key)

    def close(self):
        (self.state / "release").touch()
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=20)
        self.log.close()
        os.close(self.terminal)

    def stopped(self):
        before = self.beats
        time.sleep(0.2)
        return self.beats == before


@pytest.fixture(params=BACKENDS)
def session(tmp_path, request):
    session = Session(tmp_path, request.param)
    session.start()
    yield session
    session.close()


def test_pause_then_resume_completes_the_extraction(session):
    session.press(b"p")
    wait_for(session.stopped)
    before = session.beats
    session.press(b"p")
    wait_for(lambda: session.beats > before)
    (session.state / "release").touch()
    assert session.process.wait(timeout=20) == 0
    assert (session.out / "fixture.out").read_bytes() == RESULT


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_cancellation_leaves_a_resumable_state(session, paused, signum):
    if paused:
        session.press(b"p")
        wait_for(session.stopped)
    session.process.send_signal(signum)
    assert session.process.wait(timeout=20) == 128 + signum
    assert session.stopped(), "the decoder survived its supervisor"
    assert not (session.out / "fixture.out").exists()
    assert not list(session.out.glob(".fitunpack-native/*/farc-*"))
    log = (session.state / "log").read_text()
    assert "INTERRUPTED" in log and "Traceback" not in log

    (session.state / "release").touch()
    subprocess.run(session.command, env=session.env, check=True, capture_output=True, timeout=60)
    assert (session.out / "fixture.out").read_bytes() == RESULT


def test_unresponsive_group_is_killed_after_the_grace_period(tmp_path):
    script = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        "print('ready', flush=True); time.sleep(60)"
    )
    terminal, console = pty.openpty()
    parent = subprocess.Popen(
        [
            sys.executable, "-c",
            "from fitunpack import pause; import sys; pause.GRACE_SECONDS = 0.5;"
            "raise SystemExit(pause.supervise(sys.argv[1:]))",
            sys.executable, "-c", script,
        ],
        stdin=console, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    os.close(console)
    try:
        assert parent.stdout.readline() == b"ready\n"
        parent.terminate()
        assert parent.wait(timeout=10) == 128 + signal.SIGKILL
    finally:
        parent.kill()
        parent.wait()
        parent.stdout.close()
        os.close(terminal)
