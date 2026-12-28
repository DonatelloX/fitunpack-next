import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fitunpack.arc import ArchiveError
from fitunpack.cli import build_parser, main
from fitunpack import workers


def test_automatic_selection_is_default_and_native_can_be_forced(tmp_path, monkeypatch):
    from fitunpack import cli
    from tests.test_fitunpack import make_repack

    root = make_repack(tmp_path)
    called = {}

    def fake_extract(jobs, out, tool, **kwargs):
        called.update(tool=tool, automatic=kwargs["automatic"])

    monkeypatch.setattr(cli, "extract", fake_extract)
    assert main([str(root), "--skip-verify", "-o", str(tmp_path / "out")]) == 0
    assert called == {"tool": "built-in native", "automatic": True}
    assert main([str(root), "--native", "--skip-verify", "-o", str(tmp_path / "out")]) == 0
    assert called == {"tool": "built-in native", "automatic": False}


def test_native_and_external_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["folder", "--native", "--external"])


def test_worker_builds_lazily_caches_and_invalidates(tmp_path, monkeypatch):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    source = source_root / "crc.cpp"
    source.write_text("first")
    (source_root / "__init__.py").write_text("")
    monkeypatch.setattr(workers._native, "__file__", str(source_root / "__init__.py"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(workers.shutil, "which", lambda name: "/mock/compiler")
    commands = []

    def compile_ok(command, check):
        commands.append(command)
        Path(command[command.index("-o") + 1]).write_text(source.read_text())

    monkeypatch.setattr(workers.subprocess, "run", compile_ok)
    first = workers.worker("crc", log=lambda message: None)
    assert first.read_text() == "first"
    assert source_root not in first.parents
    assert workers.worker("crc", log=lambda message: None) == first
    assert len(commands) == 1

    source.write_text("second")
    second = workers.worker("crc", log=lambda message: None)
    assert second != first and second.read_text() == "second"
    assert len(commands) == 2


def test_worker_missing_compiler_and_failed_build_publish_nothing(
    tmp_path, monkeypatch
):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    source = source_root / "crc.cpp"
    source.write_text("source")
    (source_root / "__init__.py").write_text("")
    monkeypatch.setattr(workers._native, "__file__", str(source_root / "__init__.py"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(workers.shutil, "which", lambda name: None)
    with pytest.raises(ArchiveError, match=r"compiler g\+\+ not found"):
        workers.worker("crc", log=lambda message: None)
    assert not (tmp_path / "cache").exists()

    monkeypatch.setattr(workers.shutil, "which", lambda name: "/mock/compiler")

    def compile_fail(command, check):
        Path(command[command.index("-o") + 1]).write_text("partial")
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(workers.subprocess, "run", compile_fail)
    with pytest.raises(ArchiveError, match="failed to build native worker crc"):
        workers.worker("crc", log=lambda message: None)
    files = [path for path in (tmp_path / "cache").rglob("*") if path.is_file()]
    assert files == []


def test_packaged_xtool_imports_outside_checkout(tmp_path):
    packaged = tmp_path / "packaged"
    project = Path(__file__).parents[1]
    shutil.copytree(project / "fitunpack", packaged / "fitunpack")
    outside = tmp_path / "outside"
    outside.mkdir()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(packaged)
    subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            "from fitunpack._native.xtool_restore import restore; "
            "from fitunpack._native.xtool_scan import blocks",
        ],
        cwd=outside,
        env=env,
        check=True,
    )
