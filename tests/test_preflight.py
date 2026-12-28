"""Codec metadata, whole-chain reports and the check that precedes the checksum pass."""

import hashlib

import pytest

from fitunpack import cli, compatibility, native
from fitunpack.cli import main
from fitunpack.compatibility import CODECS, Status
from .test_farc import storing_control_archive

CHAIN = b"ktsr+xt+srep:m3yf+magic2"


@pytest.fixture
def repack(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: "/bin/farc")
    monkeypatch.setattr(native, "pinned_farc", lambda path: True)
    folder = tmp_path / "repack"
    folder.mkdir()

    def build(method, *, damage=False):
        data = storing_control_archive(b"test", b"test", method)
        digest = hashlib.md5(data).hexdigest()
        if damage:
            data = data[:-1] + bytes([data[-1] ^ 1])
        (folder / "fg-01.bin").write_bytes(data)
        (folder / "fitgirl-bins.md5").write_text(f"{digest} *fg-01.bin\n")
        return folder

    return build


def forbid_verify(monkeypatch):
    monkeypatch.setattr(cli, "verify", lambda *args, **kwargs: pytest.fail("checksum pass started"))


def test_registry_metadata_is_consistent():
    statuses = {value for name, value in vars(Status).items() if not name.startswith("_")}
    assert set(compatibility.REPORT_ORDER) <= statuses
    for name, codec in CODECS.items():
        assert codec.validation_level in statuses
        assert set(codec.supported_backends) <= set(compatibility.BACKEND_PRIORITY)
        assert bool(codec.supported_backends) != codec.rejected
        if codec.experimental or codec.rejected:
            assert codec.unsupported_reason, name
    assert CODECS["ktsr"].validation_level == Status.UNSUPPORTED
    assert CODECS["magic2"].required_capabilities == ("cls-magic2_x64.exe",)


@pytest.mark.parametrize("mode", ["--auto", "--farc", "--native"])
def test_every_blocking_method_is_reported_before_the_checksum_pass(
    repack, tmp_path, monkeypatch, capsys, mode
):
    forbid_verify(monkeypatch)
    out = tmp_path / "out"
    assert main([str(repack(CHAIN)), mode, "-o", str(out)]) == 3
    report = capsys.readouterr()
    assert "checksum check not started" in report.out
    assert "ktsr" in report.err
    if mode == "--auto":
        assert "Blocking methods: 2" in report.err
        assert "codec 0 records have no decoder" in report.err
        assert "protective purpose not established" in report.err
        rows = {line.split()[0]: line.split()[1:] for line in report.err.splitlines() if line.strip()}
        assert rows["magic2"] == rows["srep:m3yf"] == ["farc", "SUPPORTED"]
    assert not out.exists()


def test_check_prints_the_report(repack, tmp_path, capsys):
    assert main([str(repack(CHAIN)), "--check-compatibility", "-o", str(tmp_path / "out")]) == 3
    report = capsys.readouterr().out
    assert "ARCHIVE COMPATIBILITY REPORT" in report
    assert "Blocking methods: 2" in report


def test_missing_farc_does_not_hide_a_codec_without_a_decoder(repack, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: None)
    assert main([str(repack(b"ktsr+storing")), "--check-compatibility", "-o", str(tmp_path / "o")]) == 3
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["ktsr", "none", "UNSUPPORTED"] in lines
    assert ["storing", "native", "SUPPORTED"] in lines


def test_verify_only_still_reads_the_whole_archive(repack, capsys):
    assert main([str(repack(CHAIN)), "--verify-only"]) == 0
    assert "ARCHIVE_VERIFIED" in capsys.readouterr().out


def test_damaged_metadata_is_left_to_the_checksum_check(repack, tmp_path, capsys):
    folder = repack(CHAIN, damage=True)
    assert main([str(folder), "--auto", "-o", str(tmp_path / "out")]) == 1
    assert "FAIL fg-01.bin" in capsys.readouterr().out


def test_supported_archive_still_fails_its_checksum(repack, tmp_path, capsys):
    folder = repack(b"storing")
    (folder / "fitgirl-bins.md5").write_text(f"{'0' * 32} *fg-01.bin\n")
    assert main([str(folder), "--auto", "-o", str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()


def test_saved_archives_skip_the_preflight(repack, tmp_path, monkeypatch):
    out = tmp_path / "out"
    saved = out / native.WORK_NAME / "archive"
    saved.mkdir(parents=True)
    (saved / "complete.json").write_text("{}")
    started = []
    monkeypatch.setattr(cli, "verify", lambda *args, **kwargs: started.append(1) or [])
    main([str(repack(CHAIN)), "--auto", "-o", str(out)])
    assert started
