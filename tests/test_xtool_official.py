"""Streams written by official XTool releases from content made for this project."""

import gzip
import hashlib
import json
import os
from pathlib import Path
from struct import iter_unpack, pack, unpack_from
import subprocess
import zlib

import pytest

from fitunpack.arc import ArchiveError

from .test_xtool_fixtures import decode

FOLDER = Path(__file__).parent / "xtool_official"
MANIFEST = json.loads((FOLDER / "manifest.json").read_text())
STREAMS = {item["file"].split(".")[0]: item for item in MANIFEST["streams"]}
STABLE = os.environ.get("FITUNPACK_TEST_FARC")
PATCHED = os.environ.get("FITUNPACK_TEST_FARC_XTL0")
RECON = os.environ.get("FITUNPACK_TEST_RECON")
CURRENT = sorted(name for name in STREAMS if name.startswith("079"))
needs_patched = pytest.mark.skipif(not PATCHED, reason="requires farc with the XTL0 generations patch")
needs_stable = pytest.mark.skipif(not STABLE, reason="requires farc")


def load(item):
    data = gzip.decompress((FOLDER / item["file"]).read_bytes())
    assert hashlib.sha256(data).hexdigest() == item["sha256"]
    return data


@pytest.fixture
def use(monkeypatch):
    return lambda tool: monkeypatch.setattr("tests.test_xtool_fixtures.FARC", tool)


def reflate_records():
    """Yield ``(level, size, plain, hif, restored)`` from the XTool 0.7.9 Reflate stream."""
    data, original = load(STREAMS["079-reflate"]), load(MANIFEST["input"])
    at = 4 + 4 + 1 + data[8] + 4 + 4 + 1 + 4  # Magic, depth, name, resources, mode, compression, resources.
    count, _ = unpack_from("<iq", data, at)
    at += 12
    headers = list(iter_unpack("<BiiiBI", data[at:at + 18 * count]))
    at += 18 * count
    parts = []
    for kind, _, new, _, _, option in headers:
        part, at = data[at:at + new], at + new
        assert kind == 1 and option & 7 == 1
        extra = int.from_bytes(part[-4:], "little")
        parts.append((part[:-4 - extra], part[-4 - extra:-4]))
    position = 0
    for (_, old, _, _, _, option), (plain, hif) in zip(headers, parts):
        gap = unpack_from("<I", data, at)[0]
        at += 4 + gap
        position += gap
        yield option >> 3 & 0x7f, old, plain, hif, original[position:position + old]
        position += old


@needs_patched
@pytest.mark.parametrize("name", sorted(STREAMS))
def test_patched_farc_restores_every_official_stream(tmp_path, use, name):
    use(PATCHED)
    expected = load(MANIFEST["input"])
    assert decode(tmp_path, b"xt2u", load(STREAMS[name]), expected) == expected


@needs_stable
@pytest.mark.parametrize("name", CURRENT)
def test_stable_farc_restores_the_streams_of_xtool_079(tmp_path, use, name):
    use(STABLE)
    expected = load(MANIFEST["input"])
    assert decode(tmp_path, b"xt2u", load(STREAMS[name]), expected) == expected


@pytest.mark.skipif(not RECON, reason="requires fitunpack-recon")
@pytest.mark.parametrize("name", CURRENT)
def test_worker_restores_the_streams_of_xtool_079(tmp_path, name):
    source, output = tmp_path / "stream", tmp_path / "out"
    source.write_bytes(load(STREAMS[name]))
    expected = load(MANIFEST["input"])
    subprocess.run(
        [RECON, "decode", "xtool-xtl0", source, output, "--size", str(len(expected)),
         "--sha256", MANIFEST["input"]["sha256"], "--allow-unvalidated"],
        check=True, capture_output=True,
    )
    assert output.read_bytes() == expected


def test_reflate_records_are_not_plain_zlib_output():
    records = list(reflate_records())
    inflated = [zlib.decompress(restored, -15) for *_, restored in records]
    assert [plain for _, _, plain, _, _ in records] == inflated
    rebuilt = set()
    for index, (*_, restored) in enumerate(records):
        for level in range(1, 10):
            for memory in range(1, 10):
                encoder = zlib.compressobj(level, 8, -15, memory)
                if encoder.compress(inflated[index]) + encoder.flush() == restored:
                    rebuilt.add(index)
    assert len(records) - len(rebuilt) >= 2


@needs_stable
def test_legacy_xt_restores_official_reflate_data(tmp_path, use):
    """Real Reflate data in the codec 1 layout that farc documents. No public tool writes ``xt``."""
    use(STABLE)
    records = list(reflate_records())
    parts = [pack("<II", len(hif), size) + hif + plain for _, size, plain, hif, _ in records]
    payload = pack("<Ii", 0x08000000, len(records))
    payload += b"".join(pack("<BBI", 1, record[0], len(part)) for record, part in zip(records, parts))
    payload += pack("<q", sum(map(len, parts))) + b"".join(parts)
    payload += b"".join(pack("<I", 3) + b"gap" for _ in records) + pack("<I", 4) + b"tail" + pack("<i", -1)
    expected = b"".join(b"gap" + restored for *_, restored in records) + b"tail"
    assert decode(tmp_path, b"xt", payload, expected) == expected


@needs_stable
def test_altered_reflate_data_is_never_published(tmp_path, use):
    use(STABLE)
    payload, expected = bytearray(load(STREAMS["079-reflate"])), load(MANIFEST["input"])
    _, _, _, hif, _ = next(reflate_records())
    payload[payload.index(hif) + len(hif) // 2] ^= 0x55
    with pytest.raises(ArchiveError):
        decode(tmp_path, b"xt2u", bytes(payload), expected)
    assert not (tmp_path / "verified").exists()
