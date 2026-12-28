"""XTL0 streams of each XTool generation, written from the official MIT source.

Reference: github.com/Razor12911/xtool, precompressor/PrecompMain.pas (EncInit,
EncData, DecInit, DecChunk) and PrecompZLib.pas, PrecompLZ4.pas (SetBits). The
writer below follows those files, not the decoder under test. Restored bytes
come from Python's zlib and the system liblz4.

| Generation | Commit | GUID | Chunk resources | Size of empty blocks | Options |
| 0.5.3 | b7ed0e45 | yes | no | no | 5-bit codec |
| 0.6.6 | 5c4cd7a5 | no | no | no | 5-bit codec |
| 0.7.3 | 30ce6f00 | no | yes | yes | 5-bit codec |
| 0.7.9 | fde22c2c | no | yes | yes | 3-bit codec |
"""

import os
from struct import pack

import pytest

from fitunpack import native
from fitunpack.arc import ArchiveError

from .test_xtool_fixtures import decode, raw_deflate, sample, system_lz4

FARC = os.environ.get("FITUNPACK_TEST_FARC_XTL0")
pytestmark = pytest.mark.skipif(not FARC, reason="requires farc with the XTL0 generations patch")

GENERATIONS = ("0.5.3", "0.6.6", "0.7.3", "0.7.9")
# Position of each codec in the Codecs array that EncInit builds.
CODEC_INDEX = {
    "0.5.3": {"zlib": 5, "lz4": 6}, "0.6.6": {"zlib": 5, "lz4": 6},
    "0.7.3": {"zlib": 6, "lz4": 7}, "0.7.9": {"zlib": 6, "lz4": 7},
}


@pytest.fixture(autouse=True)
def patched_farc(monkeypatch):
    monkeypatch.setattr("tests.test_xtool_fixtures.FARC", FARC)


def zlib_option(generation, level, memory, window=15):
    if generation == "0.7.9":
        return (level * 10 + memory) << 3 | (window - 8) << 10
    return (level * 10 + memory) << 5 | (window - 8) << 12


def lz4hc_option(generation, level):
    # 0.6 and 0.7 also store the default acceleration, which LZ4HC ignores.
    return {
        "0.5.3": 1 | level << 5, "0.6.6": 1 | level << 5 | 1 << 15,
        "0.7.3": 1 | level << 5 | 1 << 15, "0.7.9": 1 | level << 3,
    }[generation]


def container(generation, method, chunks):
    """Encode chunks of ``([(gap, restored, data, codec, option), ...], tail)``."""
    early = generation in ("0.5.3", "0.6.6")
    resources = b"" if early else pack("<i", 0)
    output, expected = b"XTL0", b""
    if generation == "0.5.3":
        output += bytes(range(0x80, 0x90))
    output += pack("<iB", 1, len(method)) + method + pack("<i", 0)
    output += pack("<B", 0) if generation == "0.5.3" else pack("<iB", -2, 0)
    output += resources
    for streams, tail in chunks:
        output += pack("<i", len(streams))
        if streams or not early:
            output += pack("<q", sum(len(data) for _, _, data, _, _ in streams))
        for _, restored, data, codec, option in streams:
            output += pack("<BiiiBI", 0, len(restored), len(data), -1, codec, option)
        output += b"".join(data for _, _, data, _, _ in streams)
        for gap, restored, _, _, _ in streams:
            output += pack("<I", len(gap)) + gap
            expected += gap + restored
        output += pack("<I", len(tail)) + tail + resources
        expected += tail
    return output + pack("<i", -1), expected


def zlib_stream(generation, gap, data, level, memory):
    return (
        gap, raw_deflate(data, level, memory), data,
        CODEC_INDEX[generation]["zlib"], zlib_option(generation, level, memory),
    )


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize("level,memory", [*((level, 8) for level in range(1, 10)), (9, 9), (6, 9)])
def test_zlib_streams_of_every_generation(tmp_path, generation, level, memory):
    chunks = [([
        zlib_stream(generation, b"HEAD", sample(40_000, level), level, memory),
        zlib_stream(generation, b"", sample(9_000, level + 20), level, memory),
    ], b"tail")]
    payload, expected = container(generation, b"zlib", chunks)
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize(
    "first", [b"a literal chunk comes first", bytes(5_000), b"\x01" * 64, b"x"], ids=["text", "zeros", "ones", "byte"]
)
def test_literal_chunks_do_not_hide_the_framing(tmp_path, generation, first):
    stream = zlib_stream(generation, b"gap", sample(30_000, 3), 6, 8)
    payload, expected = container(
        generation, b"zlib", [([], first), ([stream], b""), ([], b"middle"), ([stream, stream], b"end")]
    )
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@pytest.mark.parametrize("generation", GENERATIONS)
def test_streams_without_records(tmp_path, generation):
    payload, expected = container(generation, b"zlib", [([], sample(20_000, 9))])
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize("level", [4, 9, 12])
def test_lz4hc_streams_of_every_generation(tmp_path, generation, level):
    data = sample(130_000, 7)
    stream = (
        b"gap", system_lz4(data, level), data,
        CODEC_INDEX[generation]["lz4"], lz4hc_option(generation, level),
    )
    payload, expected = container(generation, b"lz4hc", [([stream], b"tail")])
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@pytest.mark.parametrize("generation", GENERATIONS)
def test_truncated_and_altered_streams_are_never_published(tmp_path, generation):
    stream = zlib_stream(generation, b"gap", sample(3_000, 6), 6, 8)
    payload, expected = container(generation, b"zlib", [([stream], b"tail")])
    size = len(payload)
    broken = [payload[:cut] for cut in (4, 11, 30, 40, 60, size // 2, size - 5, size - 1)]
    middle = size // 2
    broken.append(payload[:middle] + bytes([payload[middle] ^ 1]) + payload[middle + 1:])
    for index, data in enumerate(broken):
        folder = tmp_path / str(index)
        folder.mkdir()
        with pytest.raises(ArchiveError):
            decode(folder, b"xt2u", data, expected)
        assert not (folder / "verified").exists()


@pytest.mark.parametrize("outer", GENERATIONS)
@pytest.mark.parametrize("inner", GENERATIONS)
def test_chain_of_two_generations(tmp_path, outer, inner):
    """Each stage identifies its own generation: nothing is shared between stages."""
    stream = zlib_stream(inner, b"gap", sample(30_000, 4), 6, 8)
    nested, expected = container(inner, b"zlib", [([stream, stream], b"tail")])
    payload, middle = container(outer, b"zlib", [([], nested[:20]), ([], nested[20:])])
    assert middle == nested
    assert decode(tmp_path, b"xt2u+xt2u", payload, expected) == expected


def test_patched_build_is_recognized():
    if native.farc_revision(FARC) is None:
        pytest.skip("development build")
    assert native.farc_revision(FARC).endswith("xtl0-generations.patch")
