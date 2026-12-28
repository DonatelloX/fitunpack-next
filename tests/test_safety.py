"""Sources stay untouched, checkpoints have one owner, and reports name the real cause."""

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from fitunpack import native, safety
from fitunpack.arc import ArchiveEntry, ArchiveError, ArchiveInfo, DataBlock, inspect_archive
from fitunpack.cli import main
from .test_cleanup import arguments, repack  # noqa: F401
from .test_farc import storing_control_archive
from .test_pfs0_export import DATA, repack as farc_repack, run  # noqa: F401


def snapshot(folder):
    return {
        path.relative_to(folder).as_posix(): (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
        for path in folder.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize("place", ["same", "parent", "link", "checksum folder"])
@pytest.mark.parametrize("options", [
    ["--auto"], ["--native"], ["--farc"], ["--external"], ["--cleanup"], ["--postprocess-only"],
    ["--export-nsp"], ["--auto", "--no-resume"],
])
def test_in_place_output_is_refused_before_any_write(repack, tmp_path, capsys, place, options):  # noqa: F811
    (repack / "MD5").mkdir()
    (repack / "MD5/list.md5").write_text("")
    link = tmp_path / "link"
    link.symlink_to(repack, target_is_directory=True)
    out = {"same": repack, "parent": tmp_path, "link": link, "checksum folder": repack / "MD5"}[place]
    before = snapshot(repack)
    assert main([str(repack), "--skip-verify", "-o", str(out), *options]) == 2
    assert "in-place extraction is refused" in capsys.readouterr().err
    assert snapshot(repack) == before
    assert not list(tmp_path.rglob(".fitunpack-native"))


def test_symlinked_source_inside_the_output_is_protected(repack, tmp_path, capsys):  # noqa: F811
    out = tmp_path / "out"
    out.mkdir()
    (repack / "fg-01.bin").rename(out / "stored.bin")
    (repack / "fg-01.bin").symlink_to(out / "stored.bin")
    assert main(arguments(repack)) == 2
    assert "in-place extraction is refused" in capsys.readouterr().err


def test_read_only_modes_still_accept_the_source_folder(repack, capsys):  # noqa: F811
    for options, code in ((["--list"], 0), (["--check-compatibility"], 0)):
        assert main([str(repack), "-o", str(repack), *options]) == code
    assert "warning: in-place extraction is refused" in capsys.readouterr().out


def test_subfolder_of_the_source_is_a_valid_output(repack):  # noqa: F811
    before = snapshot(repack)
    assert main([str(repack), "--skip-verify", "-o", str(repack / "game"), "--cleanup"]) == 0
    after = snapshot(repack)
    assert {name: after[name] for name in before} == before


@pytest.mark.parametrize("name, allowed", [
    (".fitunpack-native/x", False), ("a/.FitUnpack-native/lock", False),
    ("a\\.fitunpack-state.json", False), ("a/fitunpack.txt", True),
])
def test_archive_cannot_write_into_the_resume_data(name, allowed):
    entry = ArchiveEntry(name, 1, False, 0)
    info = ArchiveInfo(0, (DataBlock(1, "storing", 0, 1, (entry,)),))
    if allowed:
        safety.check_archive_paths(info, Path("fg-01.bin"))
        return
    with pytest.raises(ArchiveError, match="reserved name"):
        safety.check_archive_paths(info, Path("fg-01.bin"))


def test_checkpoint_of_other_contents_is_not_reused(repack, capsys):  # noqa: F811
    """Same path, size and time, but another archive directory."""
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (record,) = out.glob(".fitunpack-native/*/complete.json")
    data = json.loads(record.read_text())
    assert data["archive"] == record.parent.name and len(data["metadata"]) == 64
    capsys.readouterr()
    assert main(arguments(repack)) == 0
    assert "selected" not in capsys.readouterr().out
    for changed in ({**data, "metadata": "0" * 64}, {**data, "archive": "other"}, {}, "[]"):
        record.write_text(changed if isinstance(changed, str) else json.dumps(changed))
        assert main(arguments(repack)) == 0
        assert "selected native" in capsys.readouterr().out


def test_records_of_earlier_releases_are_accepted(repack, capsys):  # noqa: F811
    assert main(arguments(repack)) == 0
    (record,) = (repack.parent / "out").glob(".fitunpack-native/*/complete.json")
    record.write_text(json.dumps({"archive": record.parent.name, "files": 1}))
    capsys.readouterr()
    assert main(arguments(repack)) == 0
    assert "selected" not in capsys.readouterr().out


def test_foreign_stage_checkpoints_are_discarded(repack, capsys):  # noqa: F811
    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    (record,) = out.glob(".fitunpack-native/*/complete.json")
    record.unlink()
    (record.parent / "owner.json").write_text('{"archive": "another"}')
    (record.parent / "block-0-stage-0.bin").write_bytes(b"foreign")
    (record.parent / "block-0-stage-0.complete").write_text("complete\n")
    assert main(arguments(repack)) == 0
    assert "discarding stage checkpoints of another operation" in capsys.readouterr().out
    assert not (record.parent / "owner.json").exists()


def test_work_folder_of_another_output_is_refused(repack, tmp_path, capsys):  # noqa: F811
    work = tmp_path / "work"
    assert main(arguments(repack, "--work-dir", str(work))) == 0
    (owner,) = work.glob("*/owner.json")
    owner.write_text('{"output": "/elsewhere"}')
    assert main(arguments(repack, "--work-dir", str(work))) == 3
    assert "resume data of another output" in capsys.readouterr().err


def test_cleanup_never_selects_a_source_archive(repack):  # noqa: F811
    from fitunpack.cleanup import plan_cleanup
    from fitunpack.compatibility import profile_id
    from fitunpack.extract import Job

    out = repack.parent / "out"
    assert main(arguments(repack)) == 0
    job = Job(repack / "fg-01.bin")
    info = inspect_archive(job.archive, file_records=True)
    (folder,) = (path.parent for path in out.glob(".fitunpack-native/*/complete.json"))
    os.link(job.archive, folder / "block-9.bin")
    plan = plan_cleanup(out, [job], {job.archive: info}, profile_id(repack / "setup.exe"), {"x": "y"})
    assert (folder / "block-9.bin", "source archive") in plan.kept
    assert folder / "block-9.bin" not in {item.path for item in plan.items}


def test_export_never_packs_sources_or_resume_data(farc_repack, tmp_path, capsys):  # noqa: F811
    out = farc_repack / "game"
    export = ["--export-nsp", "--export-include", "fixture.*"]
    assert run(farc_repack, out, *export) == 0
    os.link(farc_repack / "fg-01.bin", out / "copy.bin")
    capsys.readouterr()
    assert run(farc_repack, out, "--export-nsp", "--export-include", "*.bin", "--export-overwrite") == 3
    assert "source archives cannot be exported" in capsys.readouterr().err
    (folder,) = (path.parent for path in out.glob(".fitunpack-native/*/complete.json"))
    inside = folder.relative_to(out).as_posix()
    assert run(farc_repack, out, *export, "--export-source", f"{inside}/verified", "--export-overwrite") == 3
    assert "resume data cannot be exported" in capsys.readouterr().err
    before = snapshot(farc_repack)["fg-01.bin"]
    target = ["--export-output", str(farc_repack / "fg-01.bin"), "--export-overwrite"]
    assert run(farc_repack, out, *export, *target) == 3
    assert "would replace a source file" in capsys.readouterr().err
    assert snapshot(farc_repack)["fg-01.bin"] == before
    assert (out / "fixture.out").read_bytes() == DATA


def test_export_needs_a_manifest_for_reconstruction_inputs(repack, tmp_path, capsys):  # noqa: F811
    options = ["--export-nsp", "--export-source", ".", "--export-include", "fixture.x2"]
    assert main(arguments(repack, *options)) == 3
    assert "only serves the reconstruction" in capsys.readouterr().err
    options[-1] = "game.dat"
    assert main(arguments(repack, *options)) == 0


def checksum_repack(tmp_path, entries):
    root = tmp_path / "input"
    root.mkdir()
    for name in ("fg-01.bin", "fg-02.bin"):
        (root / name).write_bytes(storing_control_archive(
            b"test", b"test", b"storing", filename=name.encode() + b".out"))
    if entries is not None:
        (root / "list.md5").write_text("".join(
            f"{digest or hashlib.md5((root / name).read_bytes()).hexdigest()} *{name}\n"
            for name, digest in entries
        ))
    return root


@pytest.mark.parametrize("entries, code, expected, absent", [
    (None, 1, "ARCHIVE_UNVERIFIED CHECKSUM_MANIFEST_MISSING: no *.md5", "use --verify-only"),
    ([("fg-01.bin", None)], 0, "CHECKSUM_MANIFEST_MISSING: 1 of 2 archives have no entry in list.md5",
     "ARCHIVE_VERIFIED"),
    ([("fg-01.bin", None), ("fg-02.bin", "0" * 32)], 1, "ARCHIVE_VERIFICATION_FAILED 1 of 2",
     "ARCHIVE_UNVERIFIED"),
    ([("fg-01.bin", None), ("fg-02.bin", None)], 0, "ARCHIVE_VERIFIED 2", "ARCHIVE_UNVERIFIED"),
])
def test_verification_result_names_its_cause(tmp_path, capsys, entries, code, expected, absent):
    root = checksum_repack(tmp_path, entries)
    assert main([str(root), "--verify-only", "-o", str(tmp_path / "out")]) == code
    report = capsys.readouterr()
    assert expected in report.out and absent not in report.out
    assert "--skip-verify" not in report.err  # It would not verify anything.


@pytest.mark.parametrize("interactive, answer, status", [
    (True, "yes", 0),
    (True, "", 1),
    (True, "interrupt", 130),
    (False, None, 1),
])
def test_extraction_without_checksums_requires_consent(
    repack, capsys, monkeypatch, interactive, answer, status,  # noqa: F811
):
    out = repack.parent / "out"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: interactive)
    prompts = []

    def respond(prompt):
        prompts.append(prompt)
        if answer == "interrupt":
            raise KeyboardInterrupt
        return answer

    monkeypatch.setattr("builtins.input", respond)
    assert main([str(repack), "--native", "-o", str(out)]) == status
    assert bool(prompts) == interactive
    if prompts:
        assert "Ctrl+C" in prompts[0]
    assert "CHECKSUM_MANIFEST_MISSING" in capsys.readouterr().out
    if status == 0:
        assert (out / "game.dat").is_file()
    else:
        assert not out.exists()


def test_blocked_archive_without_a_list_does_not_suggest_a_check(tmp_path, capsys):
    root = tmp_path / "input"
    root.mkdir()
    (root / "fg-01.bin").write_bytes(storing_control_archive(b"x", b"x", b"ktsr"))
    args = [str(root), "-o", str(tmp_path / "out")]
    assert main(args) == 3
    report = capsys.readouterr().out
    assert "CHECKSUM_MANIFEST_MISSING" in report and "use --verify-only" not in report
    (root / "list.md5").write_text(f"{'0' * 32} *fg-01.bin\n")
    assert main(args) == 3
    assert "CHECKSUM_VERIFICATION_NOT_STARTED" in capsys.readouterr().out
    assert main([*args, "--skip-verify"]) == 3
    assert not (tmp_path / "out").exists()
    assert not native.has_saved_work(tmp_path / "out")
