"""Reproducible FreeArc fixtures for the optional farc backend."""

import hashlib
import os
from pathlib import Path
from struct import pack
import subprocess
import zlib
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from fitunpack.arc import ArchiveError, MKW_POLYNOMIAL, SIGNATURE, checksum, inspect_archive
from fitunpack.progress import Progress
from fitunpack.cli import main
from fitunpack.native import extract_farc_archive
from .test_arc import integer


def test_resume_publishes_superstars_nsp_at_installer_path(tmp_path, monkeypatch):
    from fitunpack import extract, native, safety
    from fitunpack.space import estimate_space

    archive = tmp_path / "fg-01.bin"
    archive.write_bytes(storing_control_archive(b"game", b"game", b"storing", filename=b"Sonic_Superstars.nsp"))
    info = inspect_archive(archive, file_records=True)
    monkeypatch.setattr(safety, "metadata_digest", lambda _: "bbf01b39c261bf06d386de9aa42f8dc2d8d657b0abe65a903f07f5f71870b4fc")
    verified = tmp_path / "verified"
    verified.mkdir()
    (verified / "Sonic_Superstars.nsp").write_bytes(b"game")
    out = tmp_path / "out"
    out.mkdir()
    extractor = SimpleNamespace(
        work=tmp_path, out=out,
        setup_id="9750b0297dc332b068e223a4deccdafed49bb6523ee607a05f71249d6fe4d0e8",
        progress=Progress(enabled=False),
    )
    stages = []
    real_stage = extractor.progress.stage

    @contextmanager
    def spy(name, **sizes):
        with real_stage(name, **sizes) as stage:
            stages.append(stage)
            yield stage

    extractor.progress.stage = spy
    job = extract.Job(archive)
    native._Extraction.publish(extractor, job, info, verified, True)
    # The resume check reports its bytes, so the terminal shows a moving bar.
    assert [(stage.name, stage.written) for stage in stages] == [("resume CRC", len(b"game"))]
    assert (out / "data/games/Sonic_Superstars.nsp").read_bytes() == b"game"
    assert (verified / "Sonic_Superstars.nsp").read_bytes() == b"game"
    assert not (out / "Sonic_Superstars.nsp").exists()
    estimate = estimate_space(
        [job], {archive: info}, out, extractor.setup_id, {}, keep_intermediate=False, links=False,
    )
    assert estimate.output == estimate.peak == 0


def storing_control_archive(payload, expected, method, *, filename=b"fixture.out"):
    def crc(data):
        return pack("<I", checksum(data, MKW_POLYNOMIAL))

    directory = b"".join([
        integer(1), integer(1), method + b"\0",
        integer(len(payload)) * 2, integer(1), b"\0",
        filename + b"\0", integer(0), integer(len(expected)), bytes(5),
        crc(expected),
    ])
    footer = (
        integer(1) + integer(3) + b"storing\0" + integer(len(directory)) * 3
        + crc(directory) + bytes(2)
    )
    descriptor = (
        SIGNATURE + integer(4) + b"storing\0" + integer(len(footer)) * 2
        + crc(footer)
    )
    return SIGNATURE + bytes((0, 0, 6, 7)) + payload + directory + footer + descriptor + crc(descriptor)


def test_farc_only_publishes_successful_crc_checked_output(tmp_path, monkeypatch):
    monkeypatch.setenv("FARC_ARC_INI", "/must-not-be-read")
    monkeypatch.setenv("FARC_PLUGIN_DIR", "/must-not-be-loaded")
    archive, verified = tmp_path / "source.arc", tmp_path / "verified"
    archive.write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    info = inspect_archive(archive, file_records=True)
    tries = []

    def run(command, **kwargs):
        assert not any(key.startswith("FARC_") for key in kwargs["env"])
        if command[-1] == "--help":
            return subprocess.CompletedProcess(command, 0, stdout="--no-postprocess")
        assert {"--verify-crc", "--no-postprocess", "0x0895171b"} <= set(command)
        assert "--skip-existing" not in command
        staging = Path(command[command.index("--output") + 1])
        staging.mkdir()
        (staging / "fixture.out").write_bytes(b"test" if len(tries) > 1 else b"partial")
        tries.append(command)
        if len(tries) == 1:
            raise subprocess.CalledProcessError(3, command)
        return None

    monkeypatch.setattr("fitunpack.native.subprocess.run", run)
    with pytest.raises(ArchiveError, match="farc failed"):
        extract_farc_archive("/bin/farc", archive, verified, info, print)
    assert not verified.exists()
    assert not list(tmp_path.glob("farc-*"))

    with pytest.raises(ArchiveError, match="output paths or sizes"):
        extract_farc_archive("/bin/farc", archive, verified, info, print)
    assert not verified.exists()

    extract_farc_archive("/bin/farc", archive, verified, info, print)
    assert (verified / "fixture.out").read_bytes() == b"test"
    assert not list(tmp_path.glob("farc-*"))


@pytest.mark.skipif(not os.environ.get("FITUNPACK_TEST_FARC"), reason="requires an installed farc")
@pytest.mark.parametrize("method", [b"storing", b"xt", b"xt2u"])
def test_farc_cli_custom_crc_and_resume(tmp_path, monkeypatch, capsys, method):
    monkeypatch.setenv("FITUNPACK_FARC", os.environ["FITUNPACK_TEST_FARC"])
    payload = expected = b"native codec fixture\n" * 256
    if method == b"xt":
        # Legacy XTool 0.9 literal-only chunk; XTL0 uses a different header.
        payload = pack("<IiI", 0x08000000, 0, len(expected)) + expected + pack("<i", -1)
    if method == b"xt2u":
        # Synthetic named alias with an actual zlib restoration descriptor.
        compressor = zlib.compressobj(6, zlib.DEFLATED, -15, 8)
        expected = compressor.compress(payload) + compressor.flush()
        payload = (
            b"XTL0" + pack("<iB", 1, 4) + b"zlib"
            + pack("<iiBiiq", 0, -2, 0, 0, 1, len(payload))
            + pack("<BiiiBI", 0, len(expected), len(payload), -1, 6, (68 << 3) | (7 << 10))
            + payload + pack("<IIii", 0, 0, 0, -1)
        )
    archive = tmp_path / "fg-01.bin"
    raw = storing_control_archive(payload, expected, method)
    archive.write_bytes(raw)
    out = tmp_path / "out"
    manifest = tmp_path / "archives.md5"
    manifest.write_text(f"{hashlib.md5(raw).hexdigest()}  {archive.name}\n")
    args = [str(tmp_path), "--farc", "-o", str(out)]
    assert main(args) == 0
    assert (out / "fixture.out").read_bytes() == expected
    assert "all decoded file CRCs verified" in capsys.readouterr().out
    assert main(args) == 0
    assert "  $ " not in capsys.readouterr().out

    bad = bytearray(raw)
    bad[8 + {b"storing": 0, b"xt": 12, b"xt2u": 60}[method]] ^= 1
    archive.write_bytes(bad)
    assert main(args) == 1
    manifest.write_text(f"{hashlib.md5(bad).hexdigest()}  {archive.name}\n")
    assert main(args) == 3
    assert (out / "fixture.out").read_bytes() == expected


@pytest.mark.skipif(not os.environ.get("FITUNPACK_TEST_FARC"), reason="requires an installed farc")
def test_auto_uses_pinned_farc_and_stops_on_crc(tmp_path, monkeypatch, capsys):
    from fitunpack import native

    farc = Path(os.environ["FITUNPACK_TEST_FARC"]).resolve()
    monkeypatch.setenv("FITUNPACK_FARC", str(farc))
    monkeypatch.setattr(native, "FARC_SHA256", hashlib.sha256(farc.read_bytes()).hexdigest())
    archive = tmp_path / "fg-01.bin"
    archive.write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    assert main([str(tmp_path), "--auto", "--check-compatibility"]) == 0
    assert "Archive backend: farc" in capsys.readouterr().out
    out = tmp_path / "out"
    args = [str(tmp_path), "--auto", "--skip-verify", "--farc-ram-limit-mb", "64", "-o", str(out)]
    assert main(args) == 0
    assert (out / "fixture.out").read_bytes() == b"test"
    assert "--ram-limit-mb 64" in capsys.readouterr().out
    archive.write_bytes(storing_control_archive(b"evil", b"test", b"storing"))
    assert main(args) == 3
    report = capsys.readouterr()
    assert "selected farc" in report.out
    assert "selected native" not in report.out
    assert (out / "fixture.out").read_bytes() == b"test"


@pytest.mark.skipif(not os.environ.get("FITUNPACK_TEST_FARC"), reason="requires an installed farc")
def test_auto_runs_two_backends_in_one_verified_operation(tmp_path, monkeypatch, capsys):
    from fitunpack import __version__, compatibility, native
    from .test_filters import block

    farc = Path(os.environ["FITUNPACK_TEST_FARC"]).resolve()
    monkeypatch.setenv("FITUNPACK_FARC", str(farc))
    monkeypatch.setattr(native, "FARC_SHA256", hashlib.sha256(farc.read_bytes()).hexdigest())
    # Simulate the absence of one Rust capability while retaining the real native decoder.
    monkeypatch.setattr(compatibility, "FARC_VALIDATED", compatibility.FARC_VALIDATED - {"delta"})
    installer = tmp_path / "fake-innoextract"
    installer.write_text("#!/bin/sh\nexit 0\n")
    installer.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(installer))
    (tmp_path / "setup.exe").write_bytes(b"synthetic setup marker")
    (tmp_path / "fg-01.bin").write_bytes(
        storing_control_archive(b"Rust", b"Rust", b"storing", filename=b"first.out")
    )
    (tmp_path / "fg-02.bin").write_bytes(
        storing_control_archive(block(b"Native"), b"Native", b"delta", filename=b"second.out")
    )
    output = tmp_path / "out"
    args = [str(tmp_path), "--skip-verify", "-o", str(output)]
    assert main(args) == 0
    report = capsys.readouterr().out
    assert f"fitunpack {__version__}" in report.splitlines()
    assert "fg-01.bin: selected farc" in report
    assert "fg-02.bin: selected native" in report
    assert "EXTRACTION_COMPLETED" in report
    assert (output / "first.out").read_bytes() == b"Rust"
    assert (output / "second.out").read_bytes() == b"Native"
    assert main(args) == 0
    assert "selected" not in capsys.readouterr().out


def test_forced_pinned_farc_reports_ktsr_before_decoder_launch(tmp_path, monkeypatch, capsys):
    from fitunpack import compatibility, native

    archive = tmp_path / "fg-01.bin"
    archive.write_bytes(storing_control_archive(b"test", b"test", b"ktsr+xt+srep:m3yf+magic2"))
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: "/bin/farc")
    monkeypatch.setattr(native, "pinned_farc", lambda path: True)

    def unexpected(*args, **kwargs):
        pytest.fail("the pinned farc cannot decode this stage")

    monkeypatch.setattr(native, "extract_farc_archive", unexpected)
    assert main([str(tmp_path), "--farc", "--skip-verify", "-o", str(tmp_path / "out")]) == 3
    report = capsys.readouterr()
    assert "fg-01.bin: ktsr is unsupported" in report.err
    assert "rerun" not in report.err


@pytest.mark.parametrize("method, cause, hint", [
    (b"ktsr+xt+srep:m3yf+magic2", "fg-01.bin: cannot be extracted: ktsr requires a keyed", None),
    (b"xt", "fg-01.bin: stopped on purpose: no validated decoder for xt", "try: --farc, --external"),
    (b"unknown", "fg-01.bin: no compatible backend", None),
])
def test_auto_reports_cause_and_only_usable_flags(tmp_path, monkeypatch, capsys, method, cause, hint):
    from fitunpack import compatibility, native

    archive = tmp_path / "fg-01.bin"
    archive.write_bytes(storing_control_archive(b"test", b"test", method))
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: "/bin/farc")
    monkeypatch.setattr(native, "pinned_farc", lambda path: True)
    assert main([str(tmp_path), "--auto", "--skip-verify", "-o", str(tmp_path / "out")]) == 3
    report = capsys.readouterr().err
    assert cause in report
    if hint:
        assert report.rstrip().endswith(hint)
    else:
        assert not any(flag in report for flag in ("--native", "--farc", "--external"))
