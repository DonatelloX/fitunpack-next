import io
import subprocess
import sys
from time import sleep
from types import SimpleNamespace

import pytest

from fitunpack import process, progress, space
from fitunpack.arc import ArchiveEntry, ArchiveInfo, DataBlock
from fitunpack.extract import Job


def test_line_has_stage_percentage_throughput_and_overall():
    view = progress.Progress(enabled=False)
    view.plan(200)
    view.start_archive("fg-01.bin", 100, 2)
    with view.stage("srep", input_size=10):
        pass
    with view.stage("delta", output_size=100 << 20) as stage:
        stage.samples.clear()
        stage.samples.extend([(0.0, 0), (5.0, 50 << 20)])
        stage.update(written=50 << 20)
        line = view.render(stage)
    assert line == "fg-01.bin | stage 2/2 delta 50.0% | 10.0 MiB/s | overall 37.5%"
    view.finish_archive()
    assert view.finished == 100


def test_unfinished_stage_never_reports_completion():
    stage = progress.Stage("srep", output_size=10)
    stage.update(written=50)
    assert stage.fraction == 0.99
    assert progress.Stage("unknown").fraction is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc sampling")
def test_child_process_is_sampled_without_its_cooperation(tmp_path):
    lines = []
    view = progress.Progress(lines.append, stream=io.StringIO(), interval=0.05)
    script = (
        "import sys, time\n"
        "with open(sys.argv[1], 'wb', buffering=0) as stream:\n"
        "    for _ in range(20): stream.write(bytes(1 << 20)); time.sleep(0.03)\n"
    )
    with view.stage("decoder", output_size=20 << 20, children=True):
        subprocess.run([sys.executable, "-c", script, str(tmp_path / "out")], check=True)
    shares = [float(line.split("decoder ")[1].split("%")[0]) for line in lines if "--" not in line]
    assert shares == sorted(shares) and any(10 < share < 99 for share in shares)


def test_terminal_line_is_cleared_before_messages(monkeypatch):
    stream = io.StringIO()
    stream.isatty = lambda: True
    messages = []
    view = progress.Progress(messages.append, stream=stream, interval=0.01)
    with view.stage("delta", output_size=10):
        sleep(0.1)
        view.log("message")
    assert "delta 0.0%" in stream.getvalue()
    assert stream.getvalue().endswith("\r\x1b[K")
    assert messages == ["message"]


def test_active_time_limit_ignores_suspension(monkeypatch):
    monkeypatch.setattr(process, "POLL_SECONDS", 0.01)
    jumps = iter([0.0, 100_000.0, 100_000.01])
    last = [100_000.01]

    def clock():
        last[0] = next(jumps, last[0] + 0.01)
        return last[0]

    monkeypatch.setattr(process, "monotonic", clock)
    process.run_active([sys.executable, "-c", "import time; time.sleep(0.2)"], timeout=60)
    with pytest.raises(subprocess.TimeoutExpired):
        process.run_active([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.05)
    with pytest.raises(subprocess.CalledProcessError) as error:
        process.run_active([sys.executable, "-c", "raise SystemExit(4)"])
    assert error.value.returncode == 4


def info(method, packed, *sizes):
    files = tuple(ArchiveEntry(f"{index}", size, False, 0) for index, size in enumerate(sizes))
    return ArchiveInfo(0, (DataBlock(len(files), method, 0, packed, files),))


def estimate(tmp_path, data, backend, **options):
    archive = tmp_path / "a.bin"
    options = {"keep_intermediate": False, "links": True, **options}
    backends = {archive: backend} if backend else {}
    return space.estimate_space([Job(archive)], {archive: data}, tmp_path / "out", "", backends, **options)


def test_estimate_counts_staging_links_and_intermediates(tmp_path):
    data = info("delta", 400, 600, 400)
    result = estimate(tmp_path, data, "farc")
    assert (result.output, result.peak, result.exact) == (1000, 1000, True)
    assert estimate(tmp_path, data, "farc", links=False).output == 2000
    assert estimate(tmp_path, data, "native").peak == 2000
    kept = estimate(tmp_path, data, "native", keep_intermediate=True)
    assert (kept.output, kept.peak) == (2400, 2400)
    assert estimate(tmp_path, data, None).peak == 0


def test_estimate_covers_the_measured_mkw_peak(tmp_path):
    chain = "xt4mkw2+xt4mkw3+xt4mkw4+xt4mkw5+xt4mkw1+srep:m3yf+magic2"
    result = estimate(tmp_path, info(chain, 17_778_634_854, 24_127_273_288), "native")
    assert 107_387_105_767 <= result.peak < 1.1 * 107_387_105_767
    assert not result.exact


def test_insufficient_space_stops_before_decoding(tmp_path, monkeypatch, capsys):
    from fitunpack import native
    from fitunpack.cli import main
    from .test_farc import storing_control_archive

    (tmp_path / "fg-01.bin").write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    (tmp_path / "setup.exe").write_bytes(b"setup")
    monkeypatch.setattr(space.shutil, "disk_usage", lambda path: SimpleNamespace(free=3))
    monkeypatch.setattr(native._Extraction, "decode", lambda *args: pytest.fail("decoded"))
    for mode in ("--native", "--external"):
        monkeypatch.setenv("FITUNPACK_UNARC", "/bin/false")
        assert main([str(tmp_path), mode, "--skip-verify", "-o", str(tmp_path / "out")]) == 2
        assert "the output needs" in capsys.readouterr().err
