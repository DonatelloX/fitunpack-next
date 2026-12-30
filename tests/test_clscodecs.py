import pytest

from fitunpack import clscodecs, compatibility, native


@pytest.mark.parametrize("method", clscodecs.HELPERS)
def test_a_missing_compiler_blocks_the_method(method, monkeypatch, tmp_path):
    monkeypatch.setattr(clscodecs.shutil, "which", lambda name: None)
    ready, detail = compatibility.assess(method, {}, tmp_path, None)
    assert not ready
    assert "missing dependency (g++" in detail


@pytest.mark.parametrize("method", clscodecs.HELPERS)
def test_only_pinned_helpers_are_accepted(method, monkeypatch, tmp_path):
    monkeypatch.setattr(clscodecs, "missing", lambda name: [])
    (tmp_path / clscodecs.HELPERS[method]).write_bytes(b"MZ another build")
    ready, detail = compatibility.assess(method, {}, tmp_path, None)
    assert not ready
    if "platform" not in detail:
        assert "SHA-256 mismatch" in detail
    assert method in native.PINS
