"""Saved checksum results and what makes them invalid."""

import json
import os
import shutil

import pytest

from fitunpack import receipts, verify
from fitunpack.cli import main
from .test_preflight import CHAIN, repack  # noqa: F401


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state/fitunpack/receipts"


@pytest.fixture
def hashed(monkeypatch):
    original, calls = verify._hash_file, []

    def count(path, *args):
        calls.append(path.name)
        return original(path, *args)

    monkeypatch.setattr(verify, "_hash_file", count)
    return calls


def extract(folder, out, *options):
    return main([str(folder), "--auto", "-o", str(out), *options])


def test_receipt_records_the_check_and_nothing_next_to_the_archive(repack, state):  # noqa: F811
    folder = repack(CHAIN)
    before = {path.name: path.stat().st_mtime_ns for path in folder.iterdir()}
    assert main([str(folder), "--verify-only"]) == 0
    assert {path.name: path.stat().st_mtime_ns for path in folder.iterdir()} == before
    (path,) = state.iterdir()
    record = json.loads(path.read_text())
    assert {
        "manifest_sha256", "archive_path", "archive_size", "archive_mtime_ns", "archive_identity",
        "computed_checksum", "expected_checksum", "verification_timestamp", "verification_result",
    } <= set(record)
    assert record["verification_result"] == "VERIFIED"


def test_reuse_is_explicit_and_reported_apart(repack, tmp_path, hashed, capsys):  # noqa: F811
    folder = repack(b"storing")
    assert main([str(folder), "--verify-only"]) == 0
    assert "ARCHIVE_VERIFIED 1" in capsys.readouterr().out and len(hashed) == 1
    extract(folder, tmp_path / "a")
    assert len(hashed) == 2  # Without the option every run reads the archive.
    capsys.readouterr()
    extract(folder, tmp_path / "b", "--reuse-verification")
    text = capsys.readouterr().out
    assert len(hashed) == 2 and "ARCHIVE_VERIFIED_PREVIOUSLY 1" in text and "ARCHIVE_VERIFIED 1" not in text
    assert main([str(folder), "--verify-only"]) == 0
    assert len(hashed) == 3


def touch(folder):
    path = folder / "fg-01.bin"
    os.utime(path, ns=(1, 1))


def replace(folder):
    # Same bytes, size and modification time, but another file.
    path = folder / "fg-01.bin"
    copy = folder / "copy"
    shutil.copy2(path, copy)
    os.replace(copy, path)


def relist(folder):
    path = folder / "fitgirl-bins.md5"
    path.write_text(path.read_text() + "; note\n")


@pytest.mark.parametrize("change", [touch, replace, relist])
def test_any_change_invalidates_the_receipt(repack, tmp_path, hashed, change):  # noqa: F811
    folder = repack(b"storing")
    assert main([str(folder), "--verify-only"]) == 0
    change(folder)
    extract(folder, tmp_path / "out", "--reuse-verification")
    assert len(hashed) == 2


def test_damaged_archive_is_read_again_and_fails(repack, tmp_path, hashed):  # noqa: F811
    folder = repack(b"storing")
    (folder / "fitgirl-bins.md5").write_text(f"{'0' * 32} *fg-01.bin\n")
    for _ in range(2):  # A failed result is never reused.
        assert extract(folder, tmp_path / "out", "--reuse-verification") == 1
    assert len(hashed) == 2


@pytest.mark.parametrize("text", ["", "[]", "{}", "\0"])
def test_unreadable_receipts_are_ignored(repack, tmp_path, state, hashed, text):  # noqa: F811
    folder = repack(b"storing")
    assert main([str(folder), "--verify-only"]) == 0
    next(state.iterdir()).write_text(text)
    extract(folder, tmp_path / "out", "--reuse-verification")
    assert len(hashed) == 2


def test_no_receipt_for_an_archive_that_changes_while_it_is_read(tmp_path):
    path = tmp_path / "file"
    path.write_bytes(b"one")
    before = receipts.identity(path)
    path.write_bytes(b"three")
    assert not receipts.save(path, before, "m", "md5", "x", "x")
    assert receipts.find(path, "m", "md5", "x") is None


def test_blocked_run_mentions_the_earlier_check(repack, tmp_path, hashed, capsys):  # noqa: F811
    folder = repack(CHAIN)
    main([str(folder), "--verify-only"])
    capsys.readouterr()
    assert extract(folder, tmp_path / "out") == 3
    text = capsys.readouterr().out
    assert "ARCHIVE_VERIFIED_PREVIOUSLY" in text and len(hashed) == 1


def test_state_folder_failure_does_not_fail_the_check(repack, state):  # noqa: F811
    state.parent.mkdir(parents=True)
    state.write_text("a file")
    assert main([str(repack(b"storing")), "--verify-only"]) == 0
