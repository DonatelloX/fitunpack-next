"""Extraction of PFS0 payloads."""

import os

import pytest

from pfs0tool import (
    Cancelled, Control, FormatError, ResourceError, StateError, VerificationError, create, extract,
    plan_create,
)
from pfs0tool import extraction

from .test_pfs0_core import SMALL, StopAfter, assert_monotonic, out, raw, sources  # noqa: F401


@pytest.fixture
def container(sources, out):  # noqa: F811
    create(plan_create(out, input_dir=sources))
    return out


def same(sources, target):  # noqa: F811
    def content(folder):
        return {path.name: path.read_bytes() for path in folder.iterdir()}

    return content(sources) == content(target)


def test_extraction_is_byte_exact(sources, container, tmp_path):  # noqa: F811
    events = []
    extract(container, tmp_path / "x", on_event=events.append, buffer_size=SMALL, progress_interval=0)
    assert same(sources, tmp_path / "x")
    assert_monotonic(events)


def test_dry_run_writes_nothing(container, tmp_path):
    assert len(extract(container, tmp_path / "x", dry_run=True).files) == 4
    assert not (tmp_path / "x").exists()


def test_cancel_and_resume_keep_finished_files(sources, container, tmp_path):  # noqa: F811
    target = tmp_path / "x"
    stop = StopAfter("extracting", 2_000_000)
    with pytest.raises(Cancelled):
        extract(container, target, control=stop.control, on_event=stop, buffer_size=SMALL,
                progress_interval=0)
    assert sorted(path.name for path in target.iterdir()) == ["f0.bin", "f1.bin"]
    with pytest.raises(StateError):
        extract(container, target)
    result = extract(container, target, resume=True)
    assert result.skipped == ["f0.bin", "f1.bin"] and same(sources, target)


def test_existing_files(sources, container, tmp_path):  # noqa: F811
    target = tmp_path / "x"
    target.mkdir()
    (target / "f3.bin").write_bytes(b"old")
    for options in ({}, {"resume": True}):
        with pytest.raises(StateError):
            extract(container, target, **options)
        assert (target / "f3.bin").read_bytes() == b"old"
    events = []
    extract(container, target, resume=True, overwrite=True, on_event=events.append, progress_interval=0)
    assert same(sources, target)
    assert_monotonic(events)


def test_links_are_never_followed(container, tmp_path):
    target, victim = tmp_path / "x", tmp_path / "victim"
    target.mkdir()
    victim.write_bytes(b"safe")
    (target / "f3.bin").symlink_to(victim)
    with pytest.raises(StateError):
        extract(container, target)
    extract(container, target, overwrite=True, resume=True)
    assert victim.read_bytes() == b"safe" and not (target / "f3.bin").is_symlink()


def test_hostile_names(tmp_path):
    path = tmp_path / "c"
    for names in (b"a\0A\0", b".pfs0-tool.part\0"):
        rows = [(0, 0, 0)] + ([(0, 0, 2)] if names.count(b"\0") == 2 else [])
        path.write_bytes(raw(rows, names))
        with pytest.raises(FormatError):
            extract(path, tmp_path / "x")
    assert not (tmp_path / "x").exists()


def test_failures_leave_no_partial_file(container, tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(extraction, "_hash_file", lambda *args: "different")
        with pytest.raises(VerificationError):
            extract(container, tmp_path / "x")
    assert os.listdir(tmp_path / "x") == []
    monkeypatch.setattr("pfs0tool.resources.free_space", lambda path: 0)
    with pytest.raises(ResourceError):
        extract(container, tmp_path / "y")
    control = Control()
    control.cancel()
    monkeypatch.undo()
    with pytest.raises(Cancelled):
        extract(container, tmp_path / "x", control=control)
    assert os.listdir(tmp_path / "x") == []
