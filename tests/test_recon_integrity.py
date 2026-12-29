"""Integrity regressions for the updated fitunpack-recon dependency stack.

The worker now uses sha2 0.11 and describes the zlib 1.4 bundled by
libz-sys 1.1.33. These tests check the dependency pins, the shared backend
descriptors, SHA-256 on every output path and the no-replace rules around
published files.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib
import zlib
from struct import pack

import pytest

from fitunpack import reconstruction
from . import codec_fixtures as fixtures
from .codec_fixtures.sources import build

ROOT = Path(__file__).resolve().parents[1]
RECON = os.environ.get("FITUNPACK_TEST_RECON")
needs_recon = pytest.mark.skipif(not RECON, reason="requires a built fitunpack-recon")
MANIFEST = ROOT / "rust/recon/Cargo.toml"
LOCKFILE = ROOT / "rust/recon/Cargo.lock"
DESCRIPTORS = ROOT / "fitunpack/_native/deflate_backends.json"
PREFLATE_REV = "4c1c8332eac4dd2b19fbd083907cab080cb017de"

FIXTURES = fixtures.load()
STREAMS = [item for item in FIXTURES if item["codec_id"] == "deflate"]
PCF = [item for item in FIXTURES if item["codec_id"] == "precomp"]
SOURCES = build()

DIGEST_ABC = hashlib.sha256(b"abc").hexdigest()
ZLIB_CASES = {
    "empty": b"",
    "abc": b"abc",
    "repetitive": b"hello world " * 1000,
    "text": SOURCES["text"],
    "json": SOURCES["json"],
    "random": SOURCES["random"],
}
MALFORMED_ZLIB = {
    "empty": b"",
    "short": b"ZP0",
    "wrong-magic": b"ZP02\x06\x08\x0f\0",
    "extra-byte": b"ZP01\x06\x08\x0f\0extra",
    "level-10": b"ZP01\x0a\x08\x0f\0",
    "memory-0": b"ZP01\x06\x00\x0f\0",
    "memory-10": b"ZP01\x06\x0a\x0f\0",
    "window-8": b"ZP01\x06\x08\x08\0",
    "window-16": b"ZP01\x06\x08\x10\0",
    "strategy-5": b"ZP01\x06\x08\x0f\x05",
}


def invoke(*arguments, timeout=180):
    return subprocess.run(
        [RECON, *map(str, arguments)], capture_output=True, text=True, timeout=timeout
    )


def report(*arguments, timeout=180):
    result = invoke(*arguments, timeout=timeout)
    assert result.returncode == 0, result.stderr
    assert "panicked" not in result.stderr
    return json.loads(result.stdout)


def failure(*arguments, code=1, contains=None):
    result = invoke(*arguments)
    assert result.returncode == code, (result.returncode, result.stderr)
    assert not result.stdout
    if contains is not None:
        assert contains in result.stderr, result.stderr
    return result.stderr


def digest(data):
    return hashlib.sha256(data).hexdigest()


def literal_stream(parts):
    """An xt09 stream with literal chunks only, from the public framing."""
    return (
        pack("<I", 0x08000000)
        + b"".join(pack("<iI", 0, len(part)) + part for part in parts)
        + pack("<i", -1)
    )


def vlint(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) + 128)
        value = (value >> 7) - 1
    return bytes([*result, value])


def literal_pcf(data):
    """A PCF 0.4.8 file with one raw block, written from the format description."""
    assert data, "the empty PCF form has no raw block"
    return b"PCF\0\4\x08\0fixture\0" + b"\0" + vlint(len(data)) + data + b"\0\0"


def raw_deflate(plain, level=6, memory=8):
    stream = zlib.compressobj(level, zlib.DEFLATED, -15, memory)
    return stream.compress(plain) + stream.flush()


def pattern_bytes(size):
    pattern = bytes(range(251))
    return (pattern * (size // len(pattern) + 1))[:size]


# Dependency and metadata invariants.

def test_cargo_manifest_keeps_the_audited_pins():
    manifest = tomllib.loads(MANIFEST.read_text())
    assert manifest["package"]["name"] == "fitunpack-recon"
    dependencies = manifest["dependencies"]
    assert dependencies["farc-core"] == {"path": "../vendor/farc/crates/farc-core"}
    assert dependencies["preflate-rs"]["git"] == "https://github.com/microsoft/preflate-rs.git"
    assert dependencies["preflate-rs"]["rev"] == PREFLATE_REV
    assert dependencies["libz-sys"]["version"] == "=1.1.33"
    assert dependencies["libz-sys"]["default-features"] is False
    assert "static" in dependencies["libz-sys"]["features"]
    assert dependencies["sha2"].startswith("0.11")
    assert "serde" in dependencies and "serde_json" in dependencies


def test_lockfile_uses_one_consistent_sha2_family():
    lock = tomllib.loads(LOCKFILE.read_text())
    assert lock["version"] == 4
    packages = lock["package"]

    def versions(name):
        return [item["version"] for item in packages if item["name"] == name]

    assert len(versions("sha2")) == 1 and all(v.startswith("0.11.") for v in versions("sha2"))
    assert len(versions("digest")) == 1 and all(v.startswith("0.11.") for v in versions("digest"))
    assert len(versions("block-buffer")) == 1 and all(
        v.startswith("0.12.") for v in versions("block-buffer")
    )
    assert len(versions("crypto-common")) == 1 and all(
        v.startswith("0.2.") for v in versions("crypto-common")
    )
    assert len(versions("cpufeatures")) == 1 and all(
        tuple(map(int, v.split("."))) >= (0, 3, 2) for v in versions("cpufeatures")
    )
    assert len(versions("hybrid-array")) == 1
    assert versions("generic-array") == []
    assert versions("version_check") == []
    assert all(tuple(map(int, v.split("."))) >= (0, 1, 36) for v in versions("jobserver"))

    sha2 = next(item for item in packages if item["name"] == "sha2")
    assert "digest" in sha2["dependencies"]


def test_lockfile_keeps_the_upstream_pins():
    lock = tomllib.loads(LOCKFILE.read_text())
    packages = {item["name"]: item for item in lock["package"]}
    assert "source" not in packages["farc-core"]
    assert packages["farc-core"]["dependencies"]
    assert packages["preflate-rs"]["source"].endswith(f"#{PREFLATE_REV}")
    assert packages["libz-sys"]["version"] == "1.1.33"
    assert packages["fitunpack-recon"]["dependencies"] == [
        "farc-core", "libz-sys", "preflate-rs", "serde", "serde_json", "sha2"
    ]


def test_lockfile_dependency_names_resolve_and_checksums_are_well_formed():
    lock = tomllib.loads(LOCKFILE.read_text())
    packages = lock["package"]
    names = {item["name"] for item in packages}
    assert len({(item["name"], item["version"]) for item in packages}) == len(packages)
    for item in packages:
        for dependency in item.get("dependencies", []):
            assert dependency.split()[0] in names, (item["name"], dependency)
        if item.get("source", "").startswith("registry+"):
            assert re.fullmatch(r"[0-9a-f]{64}", item.get("checksum", "")), item["name"]


def test_backend_descriptors_are_valid_and_consistent_with_python():
    document = json.loads(DESCRIPTORS.read_text())
    assert document["schema"] == 1
    backends = document["backends"]
    assert len(backends) == 6
    assert len({item["backend_id"] for item in backends}) == len(backends)
    assert {item.backend_id for item in reconstruction.descriptors()} == {
        item["backend_id"] for item in backends
    }
    zlib_backend = next(item for item in backends if item["backend_id"] == "zlib")
    assert zlib_backend["implementation"] == "zlib 1.4 through libz-sys 1.1.33"
    assert zlib_backend["encoder_available"] and zlib_backend["decoder_available"]
    for item in reconstruction.descriptors():
        assert item.license and item.metadata_format and item.limits
        assert item.auto_eligible is False


def test_worker_docs_declare_zlib_1_4():
    text = (ROOT / "docs/recon-worker.md").read_text()
    assert re.search(r"\|\s*Versione\s*\|\s*zlib 1\.4\s*\|", text)


# Worker contract and embedded descriptors.

@needs_recon
def test_worker_reports_manifest_version_and_commands():
    version = tomllib.loads(MANIFEST.read_text())["package"]["version"]
    expected = {"worker": "fitunpack-recon", "version": version, "api_version": 1}
    assert report("version") == expected
    assert report("--version") == expected

    capabilities = report("capabilities")
    assert capabilities["worker"] == "fitunpack-recon"
    assert capabilities["version"] == version
    assert capabilities["api_version"] == 1
    assert set(capabilities["commands"]) == {
        "version", "capabilities", "probe", "decode", "verify", "xtool-scan", "xtool-restore-profile"
    }
    assert capabilities["in_memory_limit"] == 128 << 20
    known = {item.backend_id: item for item in reconstruction.descriptors()}
    assert {item["id"] for item in capabilities["backends"]} == set(known)
    for item in capabilities["backends"]:
        descriptor = known[item["id"]]
        assert item["available"] == descriptor.decoder_available
        assert item["kind"] == descriptor.kind
        assert item["format"] == descriptor.format_family
        assert item["versions"] == descriptor.supported_versions
        assert item["encoder"] == descriptor.encoder_available
        assert item["bit_exact"] == descriptor.bit_exact_supported
        assert item["streaming"] == descriptor.streaming_supported
        assert item["validation"] == descriptor.validation_status
        assert item["auto_eligible"] is False
        assert descriptor.auto_eligible is False
        assert item["license"] == descriptor.license


@needs_recon
def test_worker_backends_command_matches_the_embedded_descriptor_file():
    assert report("backends") == json.loads(DESCRIPTORS.read_text())
    zlib_backend = next(
        item for item in report("backends")["backends"] if item["backend_id"] == "zlib"
    )
    assert zlib_backend["implementation"] == "zlib 1.4 through libz-sys 1.1.33"


# SHA-256 and publication on every output-producing command.

@needs_recon
@pytest.mark.parametrize("parts", [
    pytest.param((), id="empty"),
    pytest.param((b"abc",), id="abc"),
    pytest.param((b"a", b"bc", b"", b"d"), id="split-literals"),
    pytest.param(
        (b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",), id="nist-448"
    ),
    pytest.param((bytes(range(256)), bytes(range(255, -1, -1))), id="binary"),
])
def test_xtool_restore_hashes_literal_outputs(tmp_path, parts):
    data = b"".join(parts)
    expected = digest(data)
    source, output = tmp_path / "stream", tmp_path / "out"
    source.write_bytes(literal_stream(parts))
    result = report("xtool-restore", source, output, "--size", len(data), "--sha256", expected)
    assert result == {"size": len(data), "sha256": expected}
    assert output.read_bytes() == data


@needs_recon
@pytest.mark.parametrize("size", [1, 63, 64, 65, (1 << 20) - 1, 1 << 20, (1 << 20) + 1, (2 << 20) + 123])
def test_xtool_restore_hashes_across_buffer_boundaries(tmp_path, size):
    data = pattern_bytes(size)
    expected = digest(data)
    source, output = tmp_path / "stream", tmp_path / "out"
    source.write_bytes(literal_stream((data[:size // 2], data[size // 2:])))
    result = report(
        "xtool-restore", source, output, "--size", size, "--sha256", expected.upper()
    )
    assert result == {"size": size, "sha256": expected}
    assert output.read_bytes() == data


@needs_recon
@pytest.mark.parametrize("wrong", [
    "0" * 64,
    DIGEST_ABC[:-1] + ("0" if DIGEST_ABC[-1] != "0" else "1"),
    "",
    "abc",
    "g" * 64,
    "0" * 63,
    DIGEST_ABC + "0",
    " " + DIGEST_ABC,
])
def test_restore_rejects_wrong_or_malformed_digest_without_output(tmp_path, wrong):
    source, output = tmp_path / "stream", tmp_path / "out"
    source.write_bytes(literal_stream((b"abc",)))
    failure(
        "xtool-restore", source, output, "--size", 3, "--sha256", wrong,
        code=1, contains="SHA-256 mismatch",
    )
    assert not output.exists()


@needs_recon
def test_restore_never_replaces_an_existing_output_file(tmp_path):
    source, output = tmp_path / "stream", tmp_path / "out"
    source.write_bytes(literal_stream((b"abc",)))
    output.write_bytes(b"keep")
    failure(
        "xtool-restore", source, output, "--size", 3, "--sha256", DIGEST_ABC.upper(),
        code=1, contains="File exists",
    )
    assert output.read_bytes() == b"keep"


@needs_recon
@pytest.mark.parametrize("name", sorted(ZLIB_CASES))
def test_zlib_restore_matches_python_stream_and_digest(tmp_path, name):
    plain = ZLIB_CASES[name]
    raw = raw_deflate(plain)
    plain_path, metadata, output = tmp_path / "plain", tmp_path / "meta", tmp_path / "out"
    plain_path.write_bytes(plain)
    metadata.write_bytes(b"ZP01\x06\x08\x0f\0")
    result = report(
        "restore", "zlib", plain_path, metadata, output,
        "--size", len(raw), "--sha256", digest(raw),
    )
    assert result == {"size": len(raw), "sha256": digest(raw)}
    assert output.read_bytes() == raw


@needs_recon
@pytest.mark.parametrize("name", ["empty", "abc", "text"])
def test_verify_split_form_reports_digest_without_writing(tmp_path, name):
    plain = ZLIB_CASES[name]
    raw = raw_deflate(plain)
    plain_path, metadata = tmp_path / "plain", tmp_path / "meta"
    plain_path.write_bytes(plain)
    metadata.write_bytes(b"ZP01\x06\x08\x0f\0")
    before = {path.name for path in tmp_path.iterdir()}
    result = report(
        "verify", "zlib", plain_path, metadata,
        "--size", len(raw), "--sha256", digest(raw).upper(),
    )
    assert result == {"size": len(raw), "sha256": digest(raw)}
    assert {path.name for path in tmp_path.iterdir()} == before


@needs_recon
@pytest.mark.parametrize("name", sorted(MALFORMED_ZLIB))
def test_restore_rejects_malformed_zlib_metadata(tmp_path, name):
    plain_path, metadata, output = tmp_path / "plain", tmp_path / "meta", tmp_path / "out"
    plain_path.write_bytes(b"abc")
    metadata.write_bytes(MALFORMED_ZLIB[name])
    failure(
        "restore", "zlib", plain_path, metadata, output, "--size", 10,
        code=1, contains="zlib:",
    )
    assert not output.exists()


@needs_recon
def test_restore_zlib_rejects_wrong_digest_without_output(tmp_path):
    plain_path, metadata, output = tmp_path / "plain", tmp_path / "meta", tmp_path / "out"
    plain_path.write_bytes(b"abc")
    metadata.write_bytes(b"ZP01\x06\x08\x0f\0")
    failure(
        "restore", "zlib", plain_path, metadata, output,
        "--size", len(raw_deflate(b"abc")), "--sha256", "0" * 64,
        code=1, contains="SHA-256 mismatch",
    )
    assert not output.exists()


@needs_recon
def test_restore_zlib_never_replaces_existing_output(tmp_path):
    plain, raw = b"abc", raw_deflate(b"abc")
    plain_path, metadata, output = tmp_path / "plain", tmp_path / "meta", tmp_path / "out"
    plain_path.write_bytes(plain)
    metadata.write_bytes(b"ZP01\x06\x08\x0f\0")
    output.write_bytes(b"keep")
    failure(
        "restore", "zlib", plain_path, metadata, output,
        "--size", len(raw), "--sha256", digest(raw),
        code=1, contains="File exists",
    )
    assert output.read_bytes() == b"keep"


@needs_recon
@pytest.mark.parametrize("size", [1, 63, 64, 65, (1 << 20) - 1, 1 << 20, (1 << 20) + 1, (2 << 20) + 123])
def test_decode_and_verify_pcf_stream_across_buffer_boundaries(tmp_path, size):
    data = pattern_bytes(size)
    expected = digest(data)
    source = tmp_path / "input.pcf"
    source.write_bytes(literal_pcf(data))

    verified = report("verify", "precomp", source, "--size", size, "--sha256", expected)
    assert verified == {"size": size, "sha256": expected}

    output = tmp_path / "out"
    decoded = report(
        "decode", "precomp", source, output, "--size", size, "--sha256", expected.upper()
    )
    assert decoded == {"size": size, "sha256": expected}
    assert output.read_bytes() == data


@needs_recon
@pytest.mark.parametrize("delta, ok", [(-1, False), (0, True), (1, True)])
def test_decode_pcf_max_size_boundary(tmp_path, delta, ok):
    size = 4096
    data = pattern_bytes(size)
    source, output = tmp_path / "input.pcf", tmp_path / "out"
    source.write_bytes(literal_pcf(data))
    maximum = size + delta
    if ok:
        result = report("decode", "precomp", source, output, "--max-size", maximum)
        assert result == {"size": size, "sha256": digest(data)}
        assert output.read_bytes() == data
    else:
        failure(
            "decode", "precomp", source, output, "--max-size", maximum,
            code=1, contains="exceeds its declared size",
        )
        assert not output.exists()


@needs_recon
def test_decode_pcf_rejects_wrong_digest_and_refuses_existing_output(tmp_path):
    data = b"abc"
    source = tmp_path / "input.pcf"
    source.write_bytes(literal_pcf(data))

    missing = tmp_path / "missing"
    failure(
        "decode", "precomp", source, missing, "--size", 3, "--sha256", "0" * 64,
        code=1, contains="SHA-256 mismatch",
    )
    assert not missing.exists()

    existing = tmp_path / "existing"
    existing.write_bytes(b"keep")
    failure(
        "decode", "precomp", source, existing, "--size", 3, "--sha256", digest(data),
        code=1, contains="File exists",
    )
    assert existing.read_bytes() == b"keep"


@needs_recon
@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in PCF])
def test_restore_container_precomp_accepts_uppercase_digest_and_rejects_wrong(tmp_path, fixture):
    path = fixtures.DATA / fixture["file"]
    size = fixture["expected_output_size"]
    expected = fixture["expected_output_sha256"]
    output = tmp_path / "out"
    result = report(
        "restore-container", "precomp", path, output,
        "--size", size, "--sha256", expected.upper(),
    )
    assert result == {"size": size, "sha256": expected}
    assert digest(output.read_bytes()) == expected

    bad = tmp_path / "bad"
    failure(
        "restore-container", "precomp", path, bad,
        "--size", size, "--sha256", "0" * 64,
        code=1, contains="SHA-256 mismatch",
    )
    assert not bad.exists()


@needs_recon
@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in STREAMS])
def test_split_reports_hashes_for_every_deflate_fixture(tmp_path, fixture):
    raw = fixtures.raw_deflate(fixture)
    source, plain_path, metadata_path = tmp_path / "stream", tmp_path / "plain", tmp_path / "meta"
    source.write_bytes(raw)
    result = report("split", "preflate-rs", source, plain_path, metadata_path)
    plain = SOURCES[fixture["source"]]
    metadata = metadata_path.read_bytes()
    assert result == {
        "backend": "preflate-rs",
        "bit_exact": True,
        "plain_size": len(plain),
        "plain_sha256": digest(plain),
        "metadata_size": len(metadata),
        "metadata_sha256": digest(metadata),
    }
    assert digest(plain) == fixture["source_sha256"]
    assert plain_path.read_bytes() == plain


@needs_recon
@pytest.mark.parametrize("occupied", ["plain", "metadata"])
def test_split_rolls_back_when_an_output_path_is_occupied(tmp_path, occupied):
    fixture = next(item for item in STREAMS if item["name"] == "zlib-text-l6")
    source, plain_path, metadata_path = tmp_path / "stream", tmp_path / "plain", tmp_path / "meta"
    source.write_bytes(fixtures.raw_deflate(fixture))
    if occupied == "plain":
        plain_path.write_bytes(b"keep")
    else:
        metadata_path.write_bytes(b"keep")
    failure("split", "preflate-rs", source, plain_path, metadata_path, code=1, contains="File exists")
    if occupied == "plain":
        assert plain_path.read_bytes() == b"keep"
        assert not metadata_path.exists()
    else:
        assert metadata_path.read_bytes() == b"keep"
        assert not plain_path.exists()


@needs_recon
def test_verify_container_requires_a_digest():
    fixture = PCF[0]
    source = fixtures.DATA / fixture["file"]
    size = fixture["expected_output_size"]
    failure(
        "verify", "precomp", source, "--size", size,
        code=2, contains="verify needs --sha256",
    )


@needs_recon
def test_verify_split_requires_a_digest_and_size(tmp_path):
    raw = raw_deflate(b"abc")
    plain_path, metadata = tmp_path / "plain", tmp_path / "meta"
    plain_path.write_bytes(b"abc")
    metadata.write_bytes(b"ZP01\x06\x08\x0f\0")
    failure(
        "verify", "zlib", plain_path, metadata, "--size", len(raw),
        code=2, contains="verify needs --sha256",
    )
    failure(
        "verify", "zlib", plain_path, metadata, "--sha256", digest(raw),
        code=2, contains="--size is required",
    )


@needs_recon
@pytest.mark.parametrize("size", [1, 4096, (1 << 20) + 1])
def test_streaming_decode_and_one_shot_restore_report_the_same_digest(tmp_path, size):
    data = pattern_bytes(size)
    expected = digest(data)
    pcf = tmp_path / "input.pcf"
    pcf.write_bytes(literal_pcf(data))
    decoded_path = tmp_path / "decoded"
    decoded = report("decode", "precomp", pcf, decoded_path, "--size", size, "--sha256", expected)

    literal = tmp_path / "stream"
    literal.write_bytes(literal_stream((data[:size // 2], data[size // 2:])))
    restored_path = tmp_path / "restored"
    restored = report(
        "xtool-restore", literal, restored_path, "--size", size, "--sha256", expected
    )
    assert decoded == restored == {"size": size, "sha256": expected}
    assert decoded_path.read_bytes() == data == restored_path.read_bytes()
