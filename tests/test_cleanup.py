"""Extraction, reconstruction and cleanup of a complete synthetic installer."""

import hashlib
import os
from pathlib import Path
import struct

import pytest

from fitunpack import compatibility, native, postprocess, workspace
from fitunpack.cli import main
from .test_native_metadata import archive_fixture, record

FINAL = b"aresource-resourceb"
GAME = b"game data" * 1000


@pytest.fixture
def repack(tmp_path, monkeypatch):
    """A resource-map installer whose archive uses the real native path."""
    root = tmp_path / "repack"
    root.mkdir()
    (root / "setup.exe").write_bytes(b"synthetic setup")
    resource_map = (
        struct.pack("<I", 2)
        + b"temp\\resource.szs\0" + struct.pack("<Q", 1)
        + b"temp\\resource.szs\0" + struct.pack("<Q", 10)
    )
    source, _ = archive_fixture(tmp_path, [
        [record("fixture.nca.map", resource_map), record("fixture.nca.sml", b"a-b")],
        [
            record("fixture.x2", struct.pack("<Q", len(FINAL))),
            record("resource.szs", b"resource", parent=1),
            record("game.dat", GAME), record("readme.txt", b"extra"),
        ],
    ], folders=("", "temp"))
    source.rename(root / "fg-01.bin")
    manifest = (
        f"{hashlib.md5(FINAL).hexdigest()} *..\\final\\fixture.nca\n"
        f"{hashlib.md5(GAME).hexdigest()} *..\\game.dat\n"
    )
    (tmp_path / "manifest.md5").write_text(manifest)
    tool = tmp_path / "innoextract"
    tool.write_text(
        "#!/bin/sh\n"
        "while [ $# -gt 0 ]; do\n"
        "  case $1 in --output-dir) dir=$2; shift ;; *fitgirl.md5) want=1 ;; esac\n"
        "  shift\n"
        "done\n"
        f"[ -z \"$want\" ] || {{ mkdir -p \"$dir/app/_Redist\" && cp '{tmp_path}/manifest.md5' "
        "\"$dir/app/_Redist/fitgirl.md5\"; }\n"
    )
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: None)
    monkeypatch.setattr(
        postprocess, "ODYSSEY_SETUP", hashlib.sha256(b"synthetic setup").hexdigest()
    )
    monkeypatch.setattr(postprocess, "ODYSSEY_STEM", "fixture")
    monkeypatch.setattr(postprocess, "ODYSSEY_RESULT", "final/fixture.nca")
    monkeypatch.setattr(postprocess, "ODYSSEY_OUTPUT_BYTES", len(FINAL))
    monkeypatch.setattr(postprocess, "ODYSSEY_CACHE_BYTES", 0)
    return root


def arguments(root, *extra):
    return [str(root), "--skip-verify", "-o", str(root.parent / "out"), *extra]


def tree(out):
    return {
        path.relative_to(out).as_posix(): path.read_bytes()
        for path in out.rglob("*") if path.is_file() and path.name != "lock"
    }


def test_default_mode_shares_blocks_between_staging_and_output(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    report = capsys.readouterr().out
    assert "automatic selection" in report and "selected native" in report
    assert "disk space: output" in report
    assert "FINAL_OUTPUT_VERIFIED" in report
    (verified,) = out.glob(".fitunpack-native/*/verified")
    assert os.path.samefile(verified / "game.dat", out / "game.dat")
    assert not list(verified.parent.glob("block-*"))
    assert main(arguments(repack)) == 0
    report = capsys.readouterr().out
    assert "selected" not in report
    assert "resuming 1 CRC-verified archives" in report
    assert "disk space: no additional space required" in report


def test_dry_run_lists_files_and_changes_nothing(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    before = tree(out)
    capsys.readouterr()
    assert main(arguments(repack, "--cleanup-dry-run")) == 0
    report = capsys.readouterr().out
    for name in ("fixture.nca.map", "fixture.nca.sml", "fixture.x2", "temp/resource.szs"):
        assert f"removable {name} " in report
    assert "removable game.dat" not in report and "removable readme.txt" not in report
    # game.dat and readme.txt keep their published link, so they free nothing.
    expected = sum(
        len(before[name])
        for name in ("fixture.nca.map", "fixture.nca.sml", "fixture.x2", "temp/resource.szs")
    ) + len(next(data for name, data in before.items() if name.endswith("complete.json")))
    assert f" {expected} bytes recoverable" in report
    assert tree(out) == before


def test_cleanup_removes_only_intermediates_and_next_run_stays_idle(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack, "--cleanup")) == 0
    assert "CLEANUP_COMPLETED" in capsys.readouterr().out
    files = tree(out)
    assert files.pop(".fitunpack-native/cleanup.json")
    assert files == {"final/fixture.nca": FINAL, "game.dat": GAME, "readme.txt": b"extra"}
    assert not (out / "temp").exists()
    assert (repack / "fg-01.bin").exists()

    assert main(arguments(repack)) == 0
    report = capsys.readouterr().out
    assert "selected" not in report and "FINAL_OUTPUT_VERIFIED" in report

    # A damaged final output falls back to a full extraction.
    (out / "final/fixture.nca").unlink()
    assert main(arguments(repack)) == 0
    assert "extracting again" in capsys.readouterr().out
    assert (out / "final/fixture.nca").read_bytes() == FINAL


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
@pytest.mark.parametrize("option", ["--cleanup-dry-run", "--cleanup"])
def test_cleanup_is_blocked_without_a_verified_final_output(repack, capsys, damage, option):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    final = out / "final/fixture.nca"
    if damage == "missing":
        final.unlink()
    else:
        final.write_bytes(b"x" * len(FINAL))
    before = tree(out)
    capsys.readouterr()
    assert main(arguments(repack, "--verify-final", option)) == 3
    assert "CLEANUP_BLOCKED" in capsys.readouterr().out
    assert tree(out) == before


def test_cleanup_is_blocked_without_an_installer_manifest(repack, monkeypatch, capsys):
    (repack.parent / "manifest.md5").unlink()
    monkeypatch.setattr(postprocess, "ODYSSEY_SETUP", "")
    monkeypatch.setattr(postprocess, "postprocess_plan", lambda *args: None)
    assert main(arguments(repack, "--cleanup")) == 3
    assert "CLEANUP" not in capsys.readouterr().out.replace("CLEANUP_BLOCKED", "")
    assert (repack.parent / "out/fixture.x2").exists()


def test_cleanup_keeps_files_it_did_not_create(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (out / "temp/mine.szs").write_bytes(b"user resource")
    (out / "fixture.x2").write_bytes(b"replaced by the user")
    outside = repack.parent / "outside"
    outside.write_bytes(b"outside")
    (out / "temp/resource.szs").unlink()
    (out / "temp/resource.szs").symlink_to(outside)
    other = out / ".fitunpack-native/0123456789abcdef01234567"
    other.mkdir()
    (other / "complete.json").write_text("{}")
    assert main(arguments(repack, "--verify-final", "--cleanup")) == 0
    report = capsys.readouterr().out
    assert "size differs from the archive record" in report
    assert "outside this selection" in report
    assert (out / "temp/mine.szs").read_bytes() == b"user resource"
    assert (out / "fixture.x2").read_bytes() == b"replaced by the user"
    assert (out / "temp/resource.szs").is_symlink() and outside.read_bytes() == b"outside"
    assert (other / "complete.json").exists()
    assert not (out / "fixture.nca.map").exists()


def test_cleanup_keeps_resume_data_without_a_published_copy(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (out / "readme.txt").unlink()
    assert main(arguments(repack, "--verify-final", "--cleanup")) == 0
    assert "no published copy of readme.txt" in capsys.readouterr().out
    assert list(out.glob(".fitunpack-native/*/verified/readme.txt"))


def test_cleanup_skips_files_changed_after_planning(repack, capsys):
    from fitunpack import cleanup
    from fitunpack.arc import inspect_archive
    from fitunpack.extract import Job

    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    job = Job(repack / "fg-01.bin")
    infos = {job.archive: inspect_archive(job.archive, file_records=True)}
    setup_id = compatibility.profile_id(repack / "setup.exe")
    with pytest.raises(native.ArchiveError, match="verified installer manifest"):
        cleanup.plan_cleanup(out, [job], infos, setup_id, None)
    plan = cleanup.plan_cleanup(out, [job], infos, setup_id, {"final/fixture.nca": "", "game.dat": ""})
    (out / "fixture.nca.sml").unlink()
    (out / "fixture.nca.sml").write_bytes(b"new")
    cleanup.apply_plan(plan, print)
    assert "changed since planning" in capsys.readouterr().out
    assert (out / "fixture.nca.sml").read_bytes() == b"new"


def test_keep_intermediate_retains_decoded_stages(repack, capsys):
    from .test_filters import block

    out = repack.parent / "out"
    payload = block(b"Native")
    from .test_farc import storing_control_archive

    (repack / "fg-02.bin").write_bytes(
        storing_control_archive(payload, b"Native", b"delta", filename=b"second.out")
    )
    assert main(arguments(repack, "--keep-intermediate")) == 0
    assert [path.read_bytes() for path in out.glob(".fitunpack-native/*/block-0-stage-0.bin")] == [b"Native"]
    assert list(out.glob(".fitunpack-native/*/input-block-0.bin"))
    assert main(arguments(repack, "--verify-final", "--cleanup")) == 0
    assert not list(out.glob(".fitunpack-native/*/block-*"))
    assert (out / "second.out").read_bytes() == b"Native"
    with pytest.raises(SystemExit):
        main(arguments(repack, "--keep-intermediate", "--cleanup"))


def test_output_without_hard_links_gets_complete_copies(repack, monkeypatch):
    real_link = os.link

    def no_links(source, target, **kwargs):
        if Path(target).name.startswith("fixture.nca") and "final" in Path(target).parts:
            return real_link(source, target, **kwargs)  # Reconstruction is out of scope.
        raise OSError(95, "hard links unsupported")

    monkeypatch.setattr(workspace.os, "link", no_links)
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (verified,) = out.glob(".fitunpack-native/*/verified")
    assert not os.path.samefile(verified / "game.dat", out / "game.dat")
    assert (out / "game.dat").read_bytes() == GAME
    assert not list(out.glob(".fitunpack-link*"))


def test_resume_detects_changes_through_a_shared_link(repack, capsys):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (out / "readme.txt").write_bytes(b"EXTRA")
    assert main(arguments(repack)) == 3
    assert "changed after extraction" in capsys.readouterr().err
    (out / "readme.txt").unlink()
    assert main(arguments(repack)) == 3
    assert "--no-resume" in capsys.readouterr().err
    assert main(arguments(repack, "--no-resume")) == 0
    assert (out / "readme.txt").read_bytes() == b"extra"


def test_partial_tree_of_an_interrupted_run_is_decoded_again(repack):
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (verified,) = out.glob(".fitunpack-native/*/verified")
    (verified.parent / "complete.json").unlink()
    (verified / "game.dat").unlink()
    (verified.parent / "farc-stale").mkdir()
    assert main(arguments(repack)) == 0
    assert (verified / "game.dat").read_bytes() == GAME
    assert not (verified.parent / "farc-stale").exists()


def test_second_process_is_refused(repack, capsys):
    out = repack.parent / "out"
    work = out / ".fitunpack-native"
    work.mkdir(parents=True)
    with workspace.locked(work):
        assert main(arguments(repack)) == 3
    assert "another fitunpack process" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [
    ("--cleanup", "--list"), ("--cleanup", "--check-compatibility"),
    ("--cleanup", "--cleanup-dry-run"), ("--cleanup-dry-run", "--postprocess-only"),
    ("--cleanup", "--verify-final", "--final-manifest", "x"),
])
def test_contradictory_cleanup_options_are_rejected(repack, extra):
    with pytest.raises(SystemExit) as error:
        main(arguments(repack, *extra))
    assert error.value.code == 2
