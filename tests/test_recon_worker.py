"""Contract of the fitunpack-recon worker and its use as a pipeline stage."""

import json
import os
import resource
from struct import pack
import subprocess

import pytest

from fitunpack import compatibility, reconstruction
from fitunpack.cli import main
from fitunpack.reconstruction import UnsupportedInput, Worker, WorkerError
from fitunpack.status import Status
from . import codec_fixtures as fixtures
from .codec_fixtures.sources import build
from .test_farc import storing_control_archive

RECON = os.environ.get("FITUNPACK_TEST_RECON")
real_recon = pytest.mark.skipif(not RECON, reason="requires a built fitunpack-recon")
PCF = [item for item in fixtures.load() if item["codec_id"] == "precomp"]
ONE = PCF[0]


def call(*arguments):
    return subprocess.run([RECON, *map(str, arguments)], capture_output=True, text=True, timeout=120)


def fake(tmp_path, body):
    tool = tmp_path / "fitunpack-recon"
    tool.write_text(f"#!/bin/sh\n{body}\n")
    tool.chmod(0o755)
    return tool


def raw_pcf(length):
    """A PCF file with one literal block, written from the public format description."""
    def vlint(value):
        out = bytearray()
        while value >= 128:
            out.append((value & 127) + 128)
            value = (value >> 7) - 1
        return bytes([*out, value])
    return b"PCF\0\4\x08\0name\0" + b"\0" + vlint(length), b"\0\0"


@real_recon
def test_capabilities_describe_the_contract():
    for arguments in (["version"], ["--version"]):
        report = json.loads(call(*arguments).stdout)
        assert report["worker"] == "fitunpack-recon" and report["api_version"] == 1
    worker = Worker(RECON)
    known = {item.backend_id: item for item in reconstruction.descriptors()}
    assert set(worker.backends) == set(known)
    for name, item in worker.backends.items():
        assert item["validation"] == known[name].validation_status
        assert item["bit_exact"] == known[name].bit_exact_supported
        assert item["auto_eligible"] is False
    with pytest.raises(WorkerError, match="FIXTURE_UNAVAILABLE"):
        worker.require("reflate")
    with pytest.raises(WorkerError, match="no backend other"):
        worker.require("other")


@real_recon
@pytest.mark.parametrize("data, name, version, backend", [
    (b"PCF\0\4\x08\0a\0\0\0", "precomp-pcf", "0.4.8", "precomp"),
    (b"PCF\0\4\x07\0a\0\0\0", "precomp-pcf", "0.4.7", None),
    (b"PCF\0\4\x08\2a\0\0\0", "precomp-pcf", "0.4.8", None),
    (b"PCF\0", "precomp-pcf", None, None),
    (pack("<II", 0x08000000, 0), "xt09", None, None), (b"\x81" * 32, "unknown", None, None),
    (b"", "unknown", None, None),
])
def test_probe_uses_only_signature_and_version(tmp_path, data, name, version, backend):
    path = tmp_path / "input"
    path.write_bytes(b"skip" + data + b"rest")
    worker = Worker(RECON)
    found = worker.probe(path, 4, len(data))
    assert (found["format"], found["version"], found["backend"]) == (name, version, backend)
    assert backend or found["reason"]
    if not backend:
        with pytest.raises(UnsupportedInput):
            worker.decode("precomp", path, tmp_path / "out", offset=4, length=len(data), maximum=99)
        assert not (tmp_path / "out").exists()


@real_recon
@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in PCF])
def test_decode_and_verify_a_span(tmp_path, fixture):
    data, size = fixtures.encoded(fixture), fixture["expected_output_size"]
    digest = fixture["expected_output_sha256"]
    path, out = tmp_path / "input", tmp_path / "out"
    path.write_bytes(b"before" + data + b"after")
    span = {"offset": 6, "length": len(data)}
    worker = Worker(RECON)
    assert worker.decode("precomp", path, out, size=size, sha256=digest, **span) == {
        "size": size, "sha256": digest}
    assert fixtures.sha256(out.read_bytes()) == digest
    with pytest.raises(WorkerError, match="exists"):
        worker.decode("precomp", path, out, size=size, **span)
    assert fixtures.sha256(out.read_bytes()) == digest
    out.unlink()
    for changes in ({"size": size - 1}, {"size": size + 1}, {"maximum": size - 1},
                    {"size": size, "sha256": "0" * 64}, {"size": size, "length": len(data) - 1},
                    {"size": size, "length": len(data) + 1}, {"size": size, "length": 1 << 40}):
        with pytest.raises(WorkerError):
            worker.decode("precomp", path, out, **{**span, **changes})
        assert not out.exists()
    options = ["--offset", 6, "--length", len(data), "--size", size]
    assert call("verify", "precomp", path, *options, "--sha256", digest).returncode == 0
    assert call("verify", "precomp", path, *options, "--sha256", "0" * 64).returncode == 1
    assert call("verify", "precomp", path, *options).returncode == 2


@real_recon
def test_verify_split_metadata(tmp_path):
    raw = fixtures.raw_deflate(next(i for i in fixtures.load() if i["name"] == "zlib-text-l6"))
    (tmp_path / "s").write_bytes(raw)
    assert call("split", "preflate-rs", tmp_path / "s", tmp_path / "p", tmp_path / "m").returncode == 0
    command = ["preflate-rs", tmp_path / "p", tmp_path / "m", "--size", len(raw), "--sha256"]
    assert call("verify", *command, fixtures.sha256(raw)).returncode == 0
    assert (tmp_path / "p").read_bytes() == build()["text"]
    assert call("verify", *command, "0" * 64).returncode == 1


@real_recon
def test_exit_codes_separate_usage_from_data():
    for arguments in ([], ["nothing"], ["decode", "precomp"], ["probe", "x", "--offset", "-1"],
                      ["capabilities", "--other"]):
        assert call(*arguments).returncode == 2, arguments
    assert call("probe", "/nonexistent").returncode == 1


@real_recon
@pytest.mark.skipif(not os.environ.get("PFS0_TEST_LARGE"), reason="writes 4 GiB; set PFS0_TEST_LARGE=1")
def test_output_beyond_4_gib_is_streamed_in_bounded_memory(tmp_path):
    size = (4 << 30) + 12345
    head, tail = raw_pcf(size)
    path = tmp_path / "large.pcf"
    with path.open("wb") as stream:
        stream.write(head)
        stream.seek(size, os.SEEK_CUR)
        stream.write(tail)
    # 512 MiB of address space: the whole file would not fit.
    result = subprocess.run(
        [RECON, "decode", "precomp", path, tmp_path / "out", "--max-size", str(size)],
        capture_output=True, text=True, timeout=600,
        preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20)),
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["size"] == size == (tmp_path / "out").stat().st_size


@real_recon
def test_memory_exhaustion_leaves_no_accepted_output(tmp_path):
    (tmp_path / "s").write_bytes(b"\0" * (64 << 20))
    result = subprocess.run(
        [RECON, "split", "preflate-rs", tmp_path / "s", tmp_path / "p", tmp_path / "m"],
        capture_output=True, timeout=120,
        preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (32 << 20, 32 << 20)),
    )
    assert result.returncode != 0 and not result.stdout
    assert not (tmp_path / "p").exists() and not (tmp_path / "m").exists()


@pytest.mark.parametrize("body, message", [
    ('echo \'{"worker":"fitunpack-recon","api_version":2,"backends":[]}\'', "expected fitunpack-recon API 1"),
    ('echo \'{"version":"0.1.0"}\'', "expected fitunpack-recon API 1"), ("echo text", "unreadable answer"),
    ("echo []", "unreadable answer"), ("echo error: broken >&2; exit 1", "broken"),
    ("kill -ABRT $$", "exit code -6"),
])
def test_incompatible_workers_are_refused(tmp_path, monkeypatch, body, message):
    tool = fake(tmp_path, body)
    with pytest.raises(WorkerError, match=message):
        Worker(tool)
    monkeypatch.setenv("FITUNPACK_RECON", str(tool))
    assert "unusable" in reconstruction.recon_status()


@pytest.fixture
def repack(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: None)
    innoextract = tmp_path / "innoextract"
    innoextract.write_text("#!/bin/sh\nexit 0\n")
    innoextract.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(innoextract))
    if RECON:
        monkeypatch.setenv("FITUNPACK_RECON", RECON)

    def make(payload, expected, method):
        root = tmp_path / "repack"
        root.mkdir(exist_ok=True)
        (root / "setup.exe").write_bytes(b"synthetic")
        (root / "fg-01.bin").write_bytes(storing_control_archive(payload, expected, method))
        return [str(root), "--skip-verify", "-o", str(tmp_path / "out")]
    return make


def original(fixture):
    """The file that went into Precomp: it is the stored input of another fixture."""
    return next(
        fixtures.encoded(item) for item in fixtures.load()
        if item["encoded_sha256"] == fixture["expected_output_sha256"]
    )


@real_recon
@pytest.mark.parametrize("method", [b"precomp", b"pref", b"precomp+storing", b"storing+pref"])
def test_native_pipeline_decodes_precomp_stages(repack, tmp_path, capsys, method):
    expected = original(ONE)
    arguments = repack(fixtures.encoded(ONE), expected, method)
    # Synthetic evidence never reaches automatic selection.
    assert main(arguments) == 3
    assert Status.SYNTHETICALLY_VALIDATED in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    assert main([*arguments, "--native"]) == 0
    assert (tmp_path / "out/fixture.out").read_bytes() == expected


@real_recon
@pytest.mark.parametrize("payload", [
    b"not a PCF file at all", b"PCF\0\4\x08\2a\0\0\0", fixtures.encoded(ONE)[:-40],
    fixtures.encoded(ONE) + b"x",
], ids=["unknown", "compressed", "truncated", "trailing"])
def test_wrong_stage_input_is_an_error(repack, tmp_path, capsys, payload):
    assert main([*repack(payload, original(ONE), b"precomp"), "--native"]) != 0
    assert "fitunpack-recon" in capsys.readouterr().err
    assert not (tmp_path / "out/fixture.out").exists()


def test_missing_worker_is_reported_before_extraction(repack, tmp_path, monkeypatch, capsys):
    arguments = repack(b"PCF", b"x", b"precomp")
    monkeypatch.setenv("FITUNPACK_RECON", str(tmp_path / "absent"))
    assert main(arguments) == 3
    error = capsys.readouterr().err
    assert Status.MISSING_DEPENDENCY in error and "fitunpack-recon" in error
    assert main([*arguments, "--native"]) != 0
    assert not (tmp_path / "out/fixture.out").exists()


@real_recon
def test_xt09_profile_checks_reconstructed_stream(tmp_path):
    import hashlib
    import zlib

    plain = b"xt09 record\x00" * 17
    source = tmp_path / "input"
    source.write_bytes(
        pack("<IiBBIBBIq", 16 << 20, 2, 0, 68, len(plain), 2, 68, len(plain), 2 * len(plain))
        + plain * 2 + pack("<IIIi", 0, 0, 0, -1)
    )
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15, 8)
    expected = (compressor.compress(plain) + compressor.flush()) * 2
    output = tmp_path / "output"
    command = ("xtool-restore-profile", source, output, "--size", len(expected), "--sha256")
    invalid = call(*command, "0" * 64)
    assert invalid.returncode != 0
    assert "SHA-256 mismatch" in invalid.stderr
    assert not output.exists()
    result = call(*command, hashlib.sha256(expected).hexdigest())
    assert result.returncode == 0, result.stderr
    assert output.read_bytes() == expected
