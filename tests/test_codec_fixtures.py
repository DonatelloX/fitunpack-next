"""Stored fixtures against independent decoders and the reconstruction backends.

Set FITUNPACK_TEST_RECON to a built fitunpack-recon to run the backend cases.
"""

import io
import json
import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
import zipfile
import zlib

import pytest

from fitunpack import reconstruction
from . import codec_fixtures as fixtures
from .codec_fixtures.sources import build
from .test_xtool_fixtures import decode, real_farc, xt_literals

RECON = os.environ.get("FITUNPACK_TEST_RECON")
real_recon = pytest.mark.skipif(not RECON, reason="requires a built fitunpack-recon")
SOURCES = build()
FIXTURES = fixtures.load()
STREAMS = [item for item in FIXTURES if item["codec_id"] == "deflate"]
# Flush points are not zlib parameters, and the stored blocks of level 0 depend
# on the caller's buffer. The zlib backend may refuse these, but not others.
ZLIB_MAY_REFUSE = {"zlib-text-flushed", "zlib-text-l0"}


def of(codec):
    return [pytest.param(item, id=item["name"]) for item in FIXTURES if item["codec_id"] == codec]


def recon(*arguments, ok=True):
    result = subprocess.run([RECON, *map(str, arguments)], capture_output=True, text=True, timeout=120)
    assert (result.returncode == 0) == ok, result.stderr
    assert "panicked" not in result.stderr
    return json.loads(result.stdout) if ok else result.stderr


def split(backend, stream, folder, ok=True):
    source = folder / "stream"
    source.write_bytes(stream)
    return recon("split", backend, source, folder / "plain", folder / "meta", ok=ok)


def restore(backend, plain, metadata, size, folder, *options, ok=True):
    (folder / "in.plain").write_bytes(plain)
    (folder / "in.meta").write_bytes(metadata)
    output = folder / "out"
    output.unlink(missing_ok=True)
    result = recon("restore", backend, folder / "in.plain", folder / "in.meta", output,
                   "--size", size, *options, ok=ok)
    assert output.exists() == ok
    return output.read_bytes() if ok else result


def test_manifest_matches_the_stored_files():
    names = {item["file"] for item in FIXTURES}
    assert names == {path.name for path in fixtures.DATA.iterdir()} and len(names) == len(FIXTURES)
    for item in FIXTURES:
        assert set(item) == fixtures.FIELDS
        assert all(str(value) for value in item.values()), item["name"]
        assert fixtures.sha256(fixtures.encoded(item)) == item["encoded_sha256"]
        assert fixtures.sha256(SOURCES[item["source"]]) == item["source_sha256"]


@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in STREAMS])
def test_independent_inflate_recovers_the_source(fixture):
    stream = zlib.decompressobj(-15)
    plain = stream.decompress(fixtures.raw_deflate(fixture)) + stream.flush()
    assert stream.eof and not stream.unused_data
    assert plain == SOURCES[fixture["source"]]
    assert fixtures.sha256(plain) == fixture["expected_output_sha256"]
    assert len(plain) == fixture["expected_output_size"]
    if fixture["kind"] == "zip":
        with zipfile.ZipFile(io.BytesIO(fixtures.encoded(fixture))) as archive:
            assert archive.testzip() is None


@real_recon
@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in STREAMS])
def test_preflate_rs_rebuilds_every_encoder(tmp_path, fixture):
    raw = fixtures.raw_deflate(fixture)
    report = split("preflate-rs", raw, tmp_path)
    assert (tmp_path / "plain").read_bytes() == SOURCES[fixture["source"]]
    assert report["plain_sha256"] == fixture["source_sha256"]
    metadata = (tmp_path / "meta").read_bytes()
    assert restore("preflate-rs", SOURCES[fixture["source"]], metadata, len(raw), tmp_path) == raw


@real_recon
@pytest.mark.parametrize("fixture", [pytest.param(item, id=item["name"]) for item in STREAMS])
def test_zlib_backend_is_exact_or_refuses(tmp_path, fixture):
    raw = fixtures.raw_deflate(fixture)
    if fixture["encoder_name"] == "zlib" and fixture["name"] not in ZLIB_MAY_REFUSE:
        split("zlib", raw, tmp_path)
        metadata = (tmp_path / "meta").read_bytes()
        assert len(metadata) == 8
        assert restore("zlib", SOURCES[fixture["source"]], metadata, len(raw), tmp_path) == raw
        return
    source = tmp_path / "stream"
    source.write_bytes(raw)
    result = subprocess.run(
        [RECON, "split", "zlib", source, tmp_path / "plain", tmp_path / "meta"],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode:
        assert "no zlib parameters reproduce this stream" in result.stderr
        assert not (tmp_path / "plain").exists()
    else:
        metadata = (tmp_path / "meta").read_bytes()
        assert restore("zlib", SOURCES[fixture["source"]], metadata, len(raw), tmp_path) == raw


@real_recon
@pytest.mark.parametrize("fixture", of("preflate"))
def test_preflate_diffs_from_the_reference_encoder(tmp_path, fixture):
    data = fixtures.encoded(fixture)
    output = restore("preflate", SOURCES[fixture["source"]], data, fixture["expected_output_size"],
                     tmp_path, "--sha256", fixture["expected_output_sha256"])
    assert fixtures.sha256(output) == fixture["expected_output_sha256"]


@real_recon
def test_preflate_formats_are_not_interchangeable(tmp_path):
    fixture = next(item for item in FIXTURES if item["name"] == "preflate-zlib-text-l6")
    size, plain = fixture["expected_output_size"], SOURCES[fixture["source"]]
    digest = "--sha256", fixture["expected_output_sha256"]
    restore("preflate-rs", plain, fixtures.encoded(fixture), size, tmp_path, *digest, ok=False)
    original = next(item for item in FIXTURES if item["name"] == "zlib-text-l6")
    split("preflate-rs", fixtures.encoded(original), tmp_path)
    foreign = (tmp_path / "meta").read_bytes()
    for backend in ("preflate", "zlib"):
        restore(backend, plain, foreign, size, tmp_path, *digest, ok=False)


@real_recon
@pytest.mark.parametrize("fixture", of("precomp"))
def test_precomp_containers(tmp_path, fixture):
    output = tmp_path / "out"
    path = fixtures.DATA / fixture["file"]
    size = fixture["expected_output_size"]
    recon("restore-container", "precomp", path, output, "--size", size,
          "--sha256", fixture["expected_output_sha256"])
    assert fixtures.sha256(output.read_bytes()) == fixture["expected_output_sha256"]
    for wrong in (size - 1, size + 1):
        recon("restore-container", "precomp", path, tmp_path / "bad", "--size", wrong, ok=False)
    assert not (tmp_path / "bad").exists()


@real_farc
@pytest.mark.parametrize("fixture", of("xtl0:preflate") + of("xtl0-guid:preflate"))
def test_farc_restores_xtl0_preflate_streams(tmp_path, fixture):
    expected = b"HEAD" + next(
        fixtures.raw_deflate(item) for item in STREAMS
        if item["name"] == fixture["name"].split("-", 2 if "guid" in fixture["name"] else 1)[-1]
    ) + b"tail"
    assert fixtures.sha256(expected) == fixture["expected_output_sha256"]
    assert decode(tmp_path, b"xt2u", fixtures.encoded(fixture), expected) == expected


@real_recon
def test_damaged_input_never_produces_a_file(tmp_path):
    raw = fixtures.raw_deflate(next(item for item in STREAMS if item["name"] == "7zip-text-x9"))
    plain = SOURCES["text"]
    for backend in ("preflate-rs", "zlib"):
        for stream in (b"", raw[:-1], raw[:len(raw) // 2], raw + b"x", b"\xff" + raw[1:]):
            split(backend, stream, tmp_path, ok=False)
            assert not (tmp_path / "plain").exists() and not (tmp_path / "meta").exists()
    split("preflate-rs", raw, tmp_path)
    metadata = (tmp_path / "meta").read_bytes()
    digest = "--sha256", fixtures.sha256(raw)
    for position in (0, 1, len(metadata) // 2, len(metadata) - 1):
        altered = metadata[:position] + bytes([metadata[position] ^ 0x10]) + metadata[position + 1:]
        (tmp_path / "in.meta").write_bytes(altered)
        output = tmp_path / f"altered{position}"
        subprocess.run([RECON, "restore", "preflate-rs", tmp_path / "plain", tmp_path / "in.meta",
                        output, "--size", str(len(raw)), *digest], capture_output=True, timeout=120)
        # Some bits of the arithmetic coder are redundant: only exact output may appear.
        assert not output.exists() or output.read_bytes() == raw
    for broken in (plain[:-1], b"x" + plain[1:], plain + b"x"):
        restore("preflate-rs", broken, metadata, len(raw), tmp_path, *digest, ok=False)


@real_recon
def test_unvalidated_and_unknown_backends_are_refused(tmp_path):
    assert "FIXTURE_UNAVAILABLE" in restore("reflate", b"", b"\6", 0, tmp_path, ok=False)
    assert "unknown reconstruction backend" in restore("other", b"", b"", 0, tmp_path, ok=False)
    assert "encoder unavailable" in split("preflate", b"\3\0", tmp_path, ok=False)


@real_recon
def test_existing_files_are_never_replaced(tmp_path):
    (tmp_path / "plain").write_bytes(b"mine")
    split("zlib", zlib.compress(b"data")[2:-4], tmp_path, ok=False)
    assert (tmp_path / "plain").read_bytes() == b"mine"
    assert not (tmp_path / "meta").exists()


@real_recon
def test_binary_and_python_share_the_descriptors():
    assert recon("backends")["backends"] == [vars(item) for item in reconstruction.descriptors()]


# XTool legacy framing. The layout constants below are literals, not decoder output.

def record(codec, part, *, level=6, size=None):
    return pack("<BBI", codec, level, len(part) if size is None else size), part


def xt09(records, *, gaps=None, tail=b"tail", block=None, count=None, magic=0x08000000, end=-1):
    body = b"".join(part for _, part in records)
    gaps = [b"gap"] * len(records) if gaps is None else gaps
    return (
        pack("<Ii", magic, len(records) if count is None else count)
        + b"".join(header for header, _ in records)
        + pack("<q", len(body) if block is None else block) + body
        + b"".join(pack("<I", len(gap)) + gap for gap in gaps)
        + pack("<I", len(tail)) + tail + pack("<i", end)
    )


def inspect(tmp_path, data, ok=True):
    path = tmp_path / "input"
    path.write_bytes(data)
    return recon("xtool-inspect", path, ok=ok)


@real_recon
def test_literal_chunks_restore_without_any_codec(tmp_path):
    data = xt_literals(b"one", b"", b"three")
    report = inspect(tmp_path, data)
    assert report["framing_valid"] and report["decoders_complete"] and report["codecs"] == {}
    recon("xtool-restore", tmp_path / "input", tmp_path / "out", "--size", 8)
    assert (tmp_path / "out").read_bytes() == b"onethree"


@real_recon
def test_valid_framing_does_not_imply_decodable_records(tmp_path):
    report = inspect(tmp_path, xt09([record(0, b"data"), record(1, b"12345678"), record(200, b"x")]))
    assert report["framing_valid"] and not report["decoders_complete"]
    assert {codec: entry["backend"] for codec, entry in report["codecs"].items()} == {
        "0": None, "1": "reflate", "200": None,
    }
    assert report["codecs"]["0"] == {"records": 1, "bytes": 4, "backend": None}
    for codec, message in ((0, "record codec 0"), (200, "record codec 200"), (1, "FIXTURE_UNAVAILABLE")):
        (tmp_path / "input").write_bytes(xt09([record(codec, bytes(8))]))
        error = recon("xtool-restore", tmp_path / "input", tmp_path / "out", "--size", 99, ok=False)
        assert message in error and not (tmp_path / "out").exists()


GOOD = [record(0, b"abcd"), record(1, b"efghij")]


@real_recon
@pytest.mark.parametrize("data", [
    pytest.param(xt09(GOOD, block=9), id="block smaller than its records"),
    pytest.param(xt09(GOOD, block=11), id="block larger than its records"),
    pytest.param(xt09(GOOD, block=-1), id="negative block"),
    pytest.param(xt09([record(0, b"abcd", size=0xFFFFFFFF)]), id="record beyond the block"),
    pytest.param(xt09([record(0, b"abcd", size=0xFFFFFFFF)], block=0xFFFFFFFF), id="oversized block"),
    pytest.param(xt09(GOOD, count=3), id="too many records declared"),
    pytest.param(xt09(GOOD, count=0x7FFFFFFF), id="unbounded record count"),
    pytest.param(xt09(GOOD, gaps=[b"gap"]), id="missing literal"),
    pytest.param(xt09(GOOD)[:-4], id="missing end marker"),
    pytest.param(xt09(GOOD) + b"x", id="data after the end marker"),
    pytest.param(pack("<III", 0x08000000, 0, 0xFFFFFFF0), id="literal offset beyond the input"),
    *(pytest.param(xt09(GOOD)[:cut], id=f"cut at {cut}") for cut in (8, 11, 19, 20, 27, 30, 41, 45)),
])
def test_inconsistent_framing_is_rejected(tmp_path, data):
    inspect(tmp_path, data, ok=False)


@real_recon
@pytest.mark.parametrize("prefix, name", [
    (b"XTL0" + pack("<i", 1), "xtl0"), (b"XTL0" + bytes(range(0x80, 0x90)), "xtl0-guid"),
    (b"XTL1" + bytes(8), "xtl-other"), (b"XTL2" + bytes(8), "xtl-other"),
    (b"XTP2" + bytes(8), "ytool"), (pack("<II", 0x04000000, 0), "unknown"),
    (b"XTL0", "unknown"), (b"", "unknown"),
])
def test_other_versions_are_identified_not_decoded(tmp_path, prefix, name):
    from fitunpack._native.xtool_format import classify

    assert inspect(tmp_path, prefix)["container"] == classify(prefix) == name
    recon("xtool-restore", tmp_path / "input", tmp_path / "out", "--size", 1, ok=False)


def test_backend_registry_rules(monkeypatch, tmp_path):
    for item in reconstruction.descriptors():
        assert item.license and item.metadata_format
        assert item.maximum_memory or item.validation_status == "FIXTURE_UNAVAILABLE"
    assert reconstruction.for_format("reflate HIF") == []  # No fixture: not eligible.
    assert [item.backend_id for item in reconstruction.for_format("preflate diff")] == ["preflate"]
    assert reconstruction.for_format("preflate diff", version="0.8.0") == []
    assert reconstruction.for_format("unknown codec 0") == []
    tool = tmp_path / "fitunpack-recon"
    monkeypatch.setenv("FITUNPACK_RECON", str(tool))
    assert reconstruction.find_recon() is None
    if RECON:
        shutil.copy(RECON, tool)
        assert Path(reconstruction.find_recon()) == tool
