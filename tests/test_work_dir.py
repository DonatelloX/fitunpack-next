"""Resume data on another filesystem, publication by copy and resource limits."""

import errno
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from fitunpack import native, resources, space, workspace
from fitunpack.arc import ArchiveError, MKW_POLYNOMIAL, checksum
from fitunpack.cli import main
from fitunpack.workers import worker
from .test_cleanup import FINAL, GAME, arguments, repack  # noqa: F401
from .test_farc import storing_control_archive


@pytest.fixture(params=["same filesystem", "other filesystem"])
def work(request, tmp_path, monkeypatch):
    root = tmp_path / "work"
    if request.param == "other filesystem":
        link = os.link

        def cross_device(source, target, **kwargs):
            if (root in Path(source).parents) != (root in Path(target).parents):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return link(source, target, **kwargs)

        monkeypatch.setattr(os, "link", cross_device)
        for module in (native, space):
            monkeypatch.setattr(module, "same_filesystem", lambda *_: False)
    return root


def folder(work, out):
    return workspace.work_folder(out, work)


def test_work_dir_holds_resume_data_and_output_is_complete(repack, work, capsys):  # noqa: F811
    out = repack.parent / "out"
    assert main(arguments(repack, "--work-dir", str(work))) == 0
    assert "FINAL_OUTPUT_VERIFIED" in capsys.readouterr().out
    assert (out / "game.dat").read_bytes() == GAME
    assert (out / "final/fixture.nca").read_bytes() == FINAL
    assert list(folder(work, out).glob("*/complete.json"))
    assert not list((out / ".fitunpack-native").glob("*/verified"))
    assert not list(out.rglob(".fitunpack-publish-*"))
    assert main(arguments(repack, "--work-dir", str(work))) == 0
    assert "selected" not in capsys.readouterr().out


def test_cleanup_covers_the_work_dir(repack, work, capsys):  # noqa: F811
    out = repack.parent / "out"
    assert main(arguments(repack, "--work-dir", str(work))) == 0
    stranger = folder(work, out) / "mine.txt"
    stranger.write_text("keep")
    assert main(arguments(repack, "--work-dir", str(work), "--cleanup-dry-run")) == 0
    assert list(folder(work, out).glob("*/verified/game.dat"))
    assert main(arguments(repack, "--work-dir", str(work), "--cleanup")) == 0
    assert "CLEANUP_COMPLETED" in capsys.readouterr().out
    assert not list(folder(work, out).glob("*/verified"))
    assert stranger.read_text() == "keep"
    assert (out / "game.dat").read_bytes() == GAME
    # The record lives with the output, so the next run stays idle with either layout.
    for extra in ((), ("--work-dir", str(work))):
        assert main(arguments(repack, *extra)) == 0
        assert "checking the final output first" in capsys.readouterr().out


def test_interrupted_publication_resumes(repack, work, monkeypatch, capsys):  # noqa: F811
    publish, calls = native.publish, []

    def fail_second(path, target, intact=None):
        calls.append(target)
        if len(calls) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        publish(path, target, intact)

    monkeypatch.setattr(native, "publish", fail_second)
    assert main(arguments(repack, "--work-dir", str(work))) == 3
    assert "No space left" in capsys.readouterr().err
    leftover = calls[0].parent / ".fitunpack-publish-killed"
    leftover.write_bytes(b"partial")
    monkeypatch.setattr(native, "publish", publish)
    assert main(arguments(repack, "--work-dir", str(work))) == 0
    report = capsys.readouterr().out
    assert "FINAL_OUTPUT_VERIFIED" in report and "selected" not in report
    assert not leftover.exists()


def test_copy_that_differs_from_its_source_is_not_published(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_bytes(b"verified")

    def no_links(*_args, **_kwargs):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(shutil, "copyfileobj", lambda _source, output, _size: output.write(b"verifieX"))
    with pytest.raises(ArchiveError, match="differs from its verified source"):
        workspace.publish(source, target)
    assert [path.name for path in tmp_path.iterdir()] == ["source"]


def test_each_filesystem_is_checked(repack, work, monkeypatch, capsys):  # noqa: F811
    out = repack.parent / "out"
    if space.same_filesystem(work, out):
        pytest.skip("one filesystem, one estimate")
    usage = shutil.disk_usage(repack)
    monkeypatch.setattr(
        shutil, "disk_usage",
        lambda path: usage._replace(free=1 if work == path or work in Path(path).parents else 1 << 40),
    )
    work.mkdir()
    assert main(arguments(repack, "--work-dir", str(work))) == 2
    captured = capsys.readouterr()
    assert "disk space (work)" in captured.out and "disk space (output)" in captured.out
    assert str(work) in captured.err
    assert not (out / "game.dat").exists()


def test_staged_copy_is_checked_against_the_archive_crc(repack, work, monkeypatch, capsys):  # noqa: F811
    out = repack.parent / "out"
    copy = shutil.copyfileobj

    def damaged(source, output, size):
        copy(source, output, size)
        output.seek(0)
        output.write(b"?")

    monkeypatch.setattr(shutil, "copyfileobj", damaged)
    copied = not space.same_filesystem(work, out)  # Otherwise the files are linked.
    assert (main(arguments(repack, "--work-dir", str(work))) != 0) == copied
    assert ("differs from its verified source" in capsys.readouterr().err) == copied
    assert (out / "game.dat").exists() != copied
    assert not list(out.rglob(".fitunpack-publish-*"))


@pytest.mark.parametrize("place", ["repack/inner", "out/inner", "out"])
def test_work_dir_stays_out_of_archives_and_output(repack, place, capsys):  # noqa: F811
    assert main(arguments(repack, "--work-dir", str(repack.parent / place))) == 2
    assert "--work-dir must be outside" in capsys.readouterr().err


def test_output_lock_also_covers_another_work_dir(repack, tmp_path, capsys):  # noqa: F811
    record = repack.parent / "out/.fitunpack-native"
    record.mkdir(parents=True)
    with workspace.locked(record):
        assert main(arguments(repack, "--work-dir", str(tmp_path / "elsewhere"))) == 3
    assert "another fitunpack process" in capsys.readouterr().err


@pytest.mark.parametrize("polynomial", [0xEDB88320, MKW_POLYNOMIAL])
def test_native_crc_matches_the_python_definition(polynomial):
    crc = native.native_checksum()
    data = bytes(range(256)) * 200
    for size in (0, 1, 7, 16383, 16384, 16385, 16391, len(data)):
        assert crc(data[:size], polynomial, 0) == checksum(data[:size], polynomial)
        assert crc(data[3:size], polynomial, 12345) == checksum(data[3:size], polynomial, 12345)


def test_magic2_time_limit_ignores_a_pause(tmp_path):
    source = Path(native.__file__).parent / "_native/magic2-test.cpp"
    binary = tmp_path / "magic2-test"
    subprocess.run([
        "g++", "-std=c++17", "-O2", "-maccumulate-outgoing-args", "-pthread", source, "-o", binary,
    ], check=True)
    result = subprocess.run([binary], check=True, capture_output=True, text=True, timeout=30)
    assert "CPU time limit" in result.stdout
    assert Path(worker("magic2")).is_file()


def scoped():
    command = [*resources.scope_command(512), "true"]
    return bool(shutil.which(command[0])) and not subprocess.run(command, capture_output=True).returncode


@pytest.mark.skipif(not scoped(), reason="requires a systemd user session")
def test_ram_limit_covers_every_worker(tmp_path):
    tool = tmp_path / "farc"
    tool.write_text(f"""#!{sys.executable}
import sys
if sys.argv[-1] == "--help":
    print("--no-postprocess")
else:
    data = bytearray(600 << 20)
    for i in range(0, len(data), 4096): data[i] = 1
""")
    tool.chmod(0o755)
    root = tmp_path / "repack"
    root.mkdir()
    (root / "fg-01.bin").write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    result = subprocess.run(
        [sys.executable, "-m", "fitunpack", root, "--farc", "--skip-verify", "-o", tmp_path / "out",
         "--ram-limit-mb", "256"],
        env={**os.environ, "FITUNPACK_FARC": str(tool)}, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 3, result.stderr
    assert "--ram-limit-mb 128" in result.stdout
    assert "a worker was stopped by --ram-limit-mb" in result.stderr


def test_ram_limit_is_refused_when_it_cannot_be_applied(repack, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv(resources.SCOPE_VARIABLE, raising=False)
    monkeypatch.setattr(resources.shutil, "which", lambda _name: None)
    with pytest.raises(SystemExit):
        main(arguments(repack, "--ram-limit-mb", "512"))
    assert "requires systemd-run" in capsys.readouterr().err
    assert not (repack.parent / "out").exists()
