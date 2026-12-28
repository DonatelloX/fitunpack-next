"""The standalone command in real processes, terminals and pipes."""

import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import sys
import time

import pytest

import pfs0tool
from pfs0tool.cli import main
from pfs0tool.render import bar_lines, compact_line

from .test_pfs0_core import out, sources, write_manifest  # noqa: F401

ROOT = Path(pfs0tool.__file__).parents[1]


def command(*arguments):
    return [sys.executable, "-m", "pfs0tool", *map(str, arguments)]


def run(*arguments):
    return subprocess.run(command(*arguments), capture_output=True, text=True, cwd=ROOT, timeout=120)


def test_complete_cycle(sources, out, tmp_path):  # noqa: F811
    done = run("create", "--input-dir", sources, "--output", out, "--write-manifest", "--write-sha256")
    assert done.returncode == 0, done.stderr
    assert "PFS0 EXPORT VERIFIED" in done.stdout and "NOT VALIDATED" in done.stdout
    assert "\x1b" not in done.stderr and "state: COMPLETED" in done.stderr  # Not a terminal.
    if shutil.which("sha256sum"):
        subprocess.run(["sha256sum", "-c", f"{out.name}.sha256"], cwd=out.parent, check=True)
    assert "f2.bin" in run("list", out).stdout
    assert json.loads(run("info", out, "--json").stdout)["files"] == 4
    done = run("verify", out, "--manifest", f"{out}.manifest.json")
    assert done.returncode == 0 and "SOURCE_MANIFEST_VERIFIED" in done.stdout
    assert "PAYLOAD_INTEGRITY_VERIFIED" not in run("verify", out).stdout
    assert run("extract", out, "--output-dir", tmp_path / "x").returncode == 0
    for path in sources.iterdir():
        assert (tmp_path / "x" / path.name).read_bytes() == path.read_bytes()


def test_json_streams_are_clean(sources, out):  # noqa: F811
    done = run("create", "--input-dir", sources, "--output", out, "--json", "--progress", "json")
    events = [json.loads(line) for line in done.stderr.splitlines()]
    assert {"state", "progress"} == {event["event"] for event in events}
    result, = map(json.loads, done.stdout.splitlines())
    assert result["status"] == "VERIFIED" and len(result["files"]) == 4
    done = run("create", "--input-dir", sources, "--output", out, "--json", "--progress", "json")
    assert done.returncode == 3
    assert json.loads(done.stderr.splitlines()[-1])["state"] == "FAILED"
    assert json.loads(done.stdout)["status"] == "FAILED"


def test_exit_codes_and_dry_run(sources, out, capsys):  # noqa: F811
    create = ["create", "--input-dir", str(sources), "--output", str(out)]
    assert main([*create, "--dry-run"]) == 0
    assert "nothing was written" in capsys.readouterr().out and not out.parent.exists()
    assert main([*create, "--quiet"]) == 0
    assert capsys.readouterr() == ("", "")
    assert main([*create, "--dry-run"]) == 3
    assert main(["list", str(sources / "f0.bin")]) == 1
    assert main(["list", str(sources / "missing")]) == 3
    assert main([*create, "--overwrite", "--buffer-size", "1K"]) == 2
    bad = write_manifest(sources, sha256="0" * 64)
    assert main(["verify", str(out), "--manifest", str(bad)]) == 1
    with pytest.raises(SystemExit):
        main([*create, "--input", "x"])
    with pytest.raises(SystemExit):
        main([*create, "--interactive-pause", "--progress", "json"])


@pytest.fixture
def slow(tmp_path):
    """Enough data to act on a running process."""
    folder = tmp_path / "slow"
    folder.mkdir()
    (folder / "data.bin").write_bytes(os.urandom(64 << 20))
    return folder


def slow_command(slow, out, *extra):  # noqa: F811
    # A slower hash makes the timing independent of the disk.
    code = (
        "import sys, time; from pfs0tool import progress; from pfs0tool.cli import main\n"
        "advance = progress.Meter.advance\n"
        "def slower(self, count): time.sleep(0.01); advance(self, count)\n"
        "progress.Meter.advance = slower\n"
        "raise SystemExit(main(sys.argv[1:]))"
    )
    return [
        sys.executable, "-c", code, "create", "--input-dir", str(slow), "--output", str(out),
        "--buffer-size", "256K", "--progress-interval", "50", *extra,
    ]


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_signals_keep_resumable_data(slow, out, signum):  # noqa: F811
    process = subprocess.Popen(
        slow_command(slow, out, "--progress", "json"), cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    for line in process.stderr:
        if json.loads(line).get("bytes_processed", 0) > 5 << 20:
            break
    process.send_signal(signum)
    rest = process.communicate(timeout=60)[1]
    assert process.returncode == 128 + signum
    assert json.loads(rest.splitlines()[-1])["state"] == "INTERRUPTED"
    assert not out.exists() and Path(f"{out}.part").exists()
    done = run("create", "--input-dir", slow, "--output", out, "--resume", "--json")
    assert done.returncode == 0 and json.loads(done.stdout)["resumed_bytes"] > 5 << 20


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="needs /proc")
def test_memory_limit_holds_below_a_large_parent(slow, out):  # noqa: F811
    ballast = bytearray(os.urandom(1 << 20) * 200)  # A child inherits ru_maxrss from here.
    code = (
        "import re, sys; from pfs0tool.cli import main\n"
        "assert main(sys.argv[1:]) == 0\n"
        "print(re.search(r'VmHWM:\\s+(\\d+)', open('/proc/self/status').read())[1])"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, "create", "--input-dir", str(slow), "--output", str(out),
         "--buffer-size", "64M", "--memory-limit", "48M", "--quiet"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert len(ballast) and done.returncode == 0, done.stderr
    assert int(done.stdout) <= 48 << 10


class Terminal:
    def __init__(self, arguments):
        self.master, slave = pty.openpty()
        self.process = subprocess.Popen(
            arguments, cwd=ROOT, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
        )
        os.close(slave)
        self.text = b""

    def read(self, seconds):
        deadline = time.monotonic() + seconds
        before = len(self.text)
        while time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.05)[0]:
                try:
                    self.text += os.read(self.master, 65536)
                except OSError:  # The other side was closed.
                    break
        return self.text[before:]

    def wait_for(self, needle, timeout=60):
        deadline = time.monotonic() + timeout
        while needle not in self.text:
            assert time.monotonic() < deadline, self.text[-2000:]
            self.read(0.1)


def test_pause_key_stops_the_work_and_resumes(slow, out):  # noqa: F811
    terminal = Terminal(slow_command(slow, out, "--interactive-pause", "--progress", "bar"))
    terminal.wait_for(b"Phase:       writing")
    os.write(terminal.master, b"p")
    terminal.wait_for(b"PAUSED")
    terminal.wait_for(b"Press P to resume.")
    size = Path(f"{out}.part").stat().st_size
    terminal.read(0.3)
    assert terminal.read(1) == b""  # No redraw and no work while paused.
    assert Path(f"{out}.part").stat().st_size == size
    os.write(terminal.master, b"P")
    terminal.wait_for(b"PFS0 EXPORT VERIFIED")
    assert terminal.process.wait(30) == 0
    assert out.exists()


def test_cancel_during_a_pause(slow, out):  # noqa: F811
    terminal = Terminal(slow_command(slow, out, "--interactive-pause", "--progress", "compact"))
    terminal.wait_for(b"PFS0 WRITING")
    os.write(terminal.master, b"p")
    terminal.wait_for(b"PAUSED")
    terminal.process.send_signal(signal.SIGINT)
    terminal.wait_for(b"INTERRUPTED")
    assert terminal.process.wait(30) == 130
    assert Path(f"{out}.checkpoint.json").exists()


def test_rendering():
    event = {
        "operation": "create", "phase": "writing", "paused": False, "phase_percent": 60.0,
        "overall_percent": 30.0, "bytes_processed": 6 << 30, "bytes_total": 10 << 30,
        "files_completed": 8, "files_total": 12, "current_file": "x.bin",
        "current_file_percent": 74.123, "speed_bytes_per_second": 1 << 20,
        "average_speed_bytes_per_second": None, "elapsed_seconds": 3661.5, "eta_seconds": 42,
        "overall_eta_seconds": None,
    }
    assert compact_line(event) == (
        "PFS0 WRITING 60.00% | 6.00 GiB / 10.00 GiB | 1.0 MiB/s | ETA 00:00:42 | 8/12 | overall 30.00%"
    )
    text = "\n".join(bar_lines(event))
    assert "[==================>-----------] 60.00%" in text and "01:01:01" in text
    assert bar_lines({**event, "phase_percent": 100.0})[2] == f"[{'=' * 30}] 100.00%"


@pytest.mark.skipif(not os.environ.get("PFS0_TEST_REFERENCE"),
                    reason="set PFS0_TEST_REFERENCE to a switch-tools build_pfs0 binary")
@pytest.mark.parametrize("sizes", [[], [1], [0], [5, 0, 70_001, 3], list(range(1, 17))])
def test_same_bytes_as_build_pfs0(tmp_path, sizes):
    folder, reference = tmp_path / "in", tmp_path / "reference.pfs0"
    folder.mkdir()
    for index, size in enumerate(sizes):
        (folder / f"{'n' * (index % 7)}{index}.bin").write_bytes(os.urandom(size))
    subprocess.run([os.environ["PFS0_TEST_REFERENCE"], folder, reference], check=True)
    with pfs0tool.Container(reference) as container:
        assert container.warnings == []
        # The reference keeps the directory order; explicit inputs reproduce it.
        inputs = [folder / entry.name for entry in container.entries]
    assert len(inputs) == len(sizes)
    ours = tmp_path / "ours.pfs0"
    pfs0tool.create(pfs0tool.plan_create(ours, inputs=inputs))
    assert ours.read_bytes() == reference.read_bytes()
