from pathlib import Path

import pytest

from fitunpack import compatibility, native, winecls
from fitunpack.arc import ArchiveError


@pytest.mark.parametrize("method", winecls.HELPERS)
def test_missing_programs_block_the_method(method, monkeypatch, tmp_path):
    monkeypatch.setattr(winecls.shutil, "which", lambda name: None)
    ready, detail = compatibility.assess(method, {}, tmp_path, None)
    assert not ready
    assert "missing dependency (wine, bwrap" in detail


@pytest.mark.parametrize("method", winecls.HELPERS)
def test_only_pinned_helpers_are_accepted(method, monkeypatch, tmp_path):
    monkeypatch.setattr(winecls, "missing", lambda name: [])
    (tmp_path / winecls.HELPERS[method]).write_bytes(b"MZ another build")
    ready, detail = compatibility.assess(method, {}, tmp_path, None)
    assert not ready
    if "platform" not in detail:
        assert "SHA-256 mismatch" in detail
    assert method in native.PINS


def test_interrupted_prefix_is_created_again(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(winecls, "_sandbox", lambda work, source: ["bwrap", "/usr/bin/wine"])
    leftover = tmp_path / "cache/fitunpack/wine-prefix/half-written"
    leftover.parent.mkdir(parents=True)
    leftover.touch()
    calls = []

    def fail(*args, **kwargs):
        raise ArchiveError("interrupted")

    monkeypatch.setattr(native, "run", fail)
    with pytest.raises(ArchiveError):
        winecls._prefix(tmp_path, tmp_path, print)
    assert not leftover.exists()

    monkeypatch.setattr(native, "run", lambda command, *args, **kwargs: calls.append(command))
    winecls._prefix(tmp_path, tmp_path, print)
    winecls._prefix(tmp_path, tmp_path, print)
    assert len(calls) == 1


def test_sandbox_has_no_network_and_no_real_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(winecls, "_tool", lambda name: f"/usr/bin/{name}")
    command = [str(part) for part in winecls._sandbox(tmp_path, tmp_path / "in")]
    assert "--unshare-all" in command and "--clearenv" in command
    assert command[command.index("/home") - 1] == "--tmpfs"
    assert str(Path.home()) not in command
