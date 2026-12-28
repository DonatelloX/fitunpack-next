"""Byte-exact xt and xt2u fixtures, decoded by the real farc inside FreeArc.

Expected bytes come from Python's zlib, the system liblz4 or literals, never
from the decoder under test. These cases cover container framing, zlib and LZ4
recompression. They do not cover Reflate or any complete real archive.
"""

import ctypes
import ctypes.util
import os
from pathlib import Path
import random
from struct import pack
import zlib

import pytest

from fitunpack import compatibility
from fitunpack._native.xtool_format import classify, xt09_record_kinds
from fitunpack.arc import ArchiveError, inspect_archive
from fitunpack.native import extract_farc_archive
from .test_farc import storing_control_archive

FARC = os.environ.get("FITUNPACK_TEST_FARC")
real_farc = pytest.mark.skipif(not FARC, reason="requires an installed farc")
TERMINATOR = pack("<i", -1)


def sample(size, seed):
    random_source = random.Random(seed)
    words = [bytes(random_source.randrange(256) for _ in range(7)) for _ in range(40)]
    return b"".join(random_source.choice(words) for _ in range(size // 7))


def raw_deflate(data, level, memory):
    stream = zlib.compressobj(level, zlib.DEFLATED, -15, memory)
    return stream.compress(data) + stream.flush()


def xt_literals(*chunks):
    return pack("<I", 0x08000000) + b"".join(
        pack("<iI", 0, len(chunk)) + chunk for chunk in chunks
    ) + TERMINATOR


def xtl0(chunks, *, legacy=False, codec=6):
    """Encode chunks of ``([(gap, data, level, memory), ...], tail)``."""
    resources = b"" if legacy else pack("<i", 0)
    encoded, expected = b"", b""
    for streams, tail in chunks:
        headers, block, gaps = b"", b"", b""
        for gap, data, level, memory in streams:
            restored = raw_deflate(data, level, memory)
            # XTool 0.4 to 0.7.3 keep the codec in 5 bits; 0.7.9 in 3 bits.
            option = level * 10 + memory
            option = option << 5 | 7 << 12 if legacy else option << 3 | 7 << 10
            headers += pack("<BiiiBI", 0, len(restored), len(data), -1, codec, option)
            block += data
            gaps += pack("<I", len(gap)) + gap
            expected += gap + restored
        encoded += resources + pack("<i", len(streams))
        if streams or not legacy:
            encoded += pack("<q", len(block))
        encoded += headers + block + gaps + pack("<I", len(tail)) + tail
        expected += tail
    if legacy:
        # XTool 0.4/0.5: a GUID follows the magic, and deduplication is one byte.
        header = b"XTL0" + bytes(range(0x80, 0x90)) + pack("<iB", 1, 4) + b"zlib" + pack("<iB", 0, 0)
    else:
        header = b"XTL0" + pack("<iB", 1, 4) + b"zlib" + pack("<iiB", 0, -2, 0)
    return header + encoded + resources + TERMINATOR, expected


def decode(tmp_path, method, payload, expected):
    archive = tmp_path / "fixture.bin"
    archive.write_bytes(storing_control_archive(payload, expected, method))
    verified = tmp_path / "verified"
    info = inspect_archive(archive, file_records=True)
    extract_farc_archive(FARC, archive, verified, info, lambda message: None)
    return (verified / "fixture.out").read_bytes()


def xtl0_lz4(data, restored, level, *, legacy, name):
    """One LZ4 stream. Level 0 means the fast encoder, otherwise LZ4HC."""
    if legacy:
        codec, option = 6, (1 | level << 5) if level else 0
        header = b"XTL0" + bytes(range(0x80, 0x90)) + pack("<iB", 1, len(name)) + name + pack("<iB", 0, 0)
    else:
        codec, option = 7, (1 | level << 3) if level else 1 << 7
        header = b"XTL0" + pack("<iB", 1, len(name)) + name + pack("<iiBi", 0, -2, 0, 0)
    return (
        header + pack("<iq", 1, len(data))
        + pack("<BiiiBI", 0, len(restored), len(data), -1, codec, option) + data
        + pack("<I", 3) + b"gap" + pack("<I", 4) + b"tail"
        + (b"" if legacy else pack("<i", 0)) + TERMINATOR
    )


def system_lz4(data, level):
    path = ctypes.util.find_library("lz4")
    if not path:
        pytest.skip("requires the system liblz4")
    library = ctypes.CDLL(path)
    output = ctypes.create_string_buffer(library.LZ4_compressBound(len(data)))
    if level:
        size = library.LZ4_compress_HC(data, output, len(data), len(output), level)
    else:
        size = library.LZ4_compress_default(data, output, len(data), len(output))
    assert size > 0
    restored = output.raw[:size]
    check = ctypes.create_string_buffer(len(data))
    assert library.LZ4_decompress_safe(restored, check, size, len(data)) == len(data)
    assert check.raw == data
    return restored


CHUNKS = [
    ([(b"HEAD", sample(40_000, 1), 6, 8), (b"", sample(9_000, 2), 9, 9)], b"tail"),
    ([], b"a literal-only chunk"),
    ([(b"x" * 70_000, sample(120_000, 3), 1, 8)], b""),
]


@real_farc
def test_xt_joins_literal_chunks_in_order(tmp_path):
    chunks = [sample(50_000, 4), b"", b"end"]
    assert decode(tmp_path, b"xt", xt_literals(*chunks), b"".join(chunks)) == b"".join(chunks)


@real_farc
def test_xt_rejects_the_record_kind_seen_in_the_unsupported_profile(tmp_path):
    # Codec 0 with a consistent envelope: only the record kind is unknown.
    payload = (
        pack("<IiBBI", 0x08000000, 1, 0, 6, 4) + pack("<q", 4) + b"data"
        + pack("<I", 0) + pack("<I", 0) + TERMINATOR
    )
    with pytest.raises(ArchiveError, match="farc failed"):
        decode(tmp_path, b"xt", payload, b"data")
    assert not (tmp_path / "verified").exists()


@real_farc
def test_xt2u_restores_zlib_streams_across_chunks(tmp_path):
    # GUID streams need the patched farc: see test_xtool_generations.py.
    payload, expected = xtl0(CHUNKS)
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@real_farc
@pytest.mark.parametrize("level", range(1, 10))
def test_xt2u_restores_each_zlib_level(tmp_path, level):
    payload, expected = xtl0([([(b"", sample(60_000, level), level, 8)], b"")])
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


@real_farc
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("level", [0, 4, 9, 12])
def test_xt2u_restores_lz4_streams(tmp_path, legacy, level):
    data = sample(130_000, 7)
    restored = system_lz4(data, level)
    # XTool's unity scanner records its blocks as lz4 or lz4hc streams.
    payload = xtl0_lz4(data, restored, level, legacy=legacy, name=b"unity:lz4hc")
    expected = b"gap" + restored + b"tail"
    assert decode(tmp_path, b"xt2u", payload, expected) == expected


def test_container_is_identified_by_content():
    assert classify(xtl0(CHUNKS)[0]) == "xtl0"
    assert classify(xtl0(CHUNKS, legacy=True, codec=5)[0]) == "xtl0-guid"
    records = pack("<Ii", 0x08000000, 2) + pack("<BBI", 0, 6, 4) + pack("<BBI", 1, 6, 4)
    assert classify(xt_literals(b"data")) == classify(records) == "xt09"
    assert xt09_record_kinds(records) == {0, 1}
    assert xt09_record_kinds(records[:-1]) == {0}
    for other in (b"", b"XTL0", b"ArC\x01" + bytes(8)):
        assert classify(other) == "unknown"
    with pytest.raises(ValueError):
        xt09_record_kinds(xtl0(CHUNKS)[0])


def test_incomplete_archive_is_reported_as_such(tmp_path):
    archive = tmp_path / "fixture.bin"
    data = sample(20_000, 8)
    complete = storing_control_archive(data, data, b"xt2u")
    archive.write_bytes(complete[:len(complete) // 2])
    with pytest.raises(ArchiveError, match="its end is missing after"):
        inspect_archive(archive)


@real_farc
@pytest.mark.parametrize("method", [b"xt", b"xt2u"])
def test_truncated_and_altered_streams_are_never_published(tmp_path, method):
    if method == b"xt":
        expected = sample(3_000, 5)
        payload = xt_literals(expected[:2_000], expected[2_000:])
    else:
        payload, expected = xtl0([([(b"gap", sample(3_000, 6), 6, 8)], b"tail")])
    size = len(payload)
    broken = [payload[:cut] for cut in (4, 11, size // 2, size - 5, size - 4, size - 1)]
    for position in (size // 3, size // 2):
        broken.append(payload[:position] + bytes([payload[position] ^ 1]) + payload[position + 1:])
    for index, data in enumerate(broken):
        folder = tmp_path / str(index)
        folder.mkdir()
        with pytest.raises(ArchiveError):
            decode(folder, method, data, expected)
        assert not (folder / "verified").exists()


@pytest.mark.parametrize("method", [b"xt", b"xt2u", b"ktsr", b"ktsr+xt2u"])
def test_unproven_methods_stay_out_of_automatic_selection(tmp_path, method):
    archive = tmp_path / "fixture.bin"
    archive.write_bytes(storing_control_archive(b"test", b"test", method))
    info = inspect_archive(archive, file_records=True)
    ((_, selected, _),) = compatibility.archive_plans(
        [(archive, info)], farc="/bin/farc", aliases={}, helper_dir=Path(tmp_path),
        helper_error=None, setup_id="", mode="auto",
    )
    assert selected is None
