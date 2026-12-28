"""ZSTDrec descriptor framing and restoration order."""

import struct

import pytest

from fitunpack.arc import ArchiveError
from fitunpack import zstdrec


class FixtureCompressor:
    def ZSTD_compressBound(self, size):
        return size + 8

    def ZSTD_compress(self, output, capacity, data, size, level):
        result = bytes([level]) + data
        output.raw = result
        return len(result)

    def ZSTD_isError(self, result):
        return False


def fixture():
    return (
        struct.pack("<ibiq", 1, 8, 3, 3)
        + b"abc" + struct.pack("<i", 1) + b"x"
        + struct.pack("<i", 2) + b"yz"
        + struct.pack("<ii", 0, 1) + b"!"
        + struct.pack("<i", -1)
    )


def test_restores_frames_and_literal_spans(tmp_path, monkeypatch):
    monkeypatch.setattr(zstdrec, "library", FixtureCompressor)
    source, target = tmp_path / "input", tmp_path / "output"
    data = fixture()
    source.write_bytes(b"prefix" + data + b"suffix")
    zstdrec.restore(source, 6, len(data), target, 8)
    assert target.read_bytes() == b"x\x08abcyz!"


@pytest.mark.parametrize("data, limit, error", [
    (fixture()[:-1], 8, "truncated"),
    (fixture() + b"x", 8, "trailing"),
    (fixture(), 7, "literal span"),
])
def test_rejects_bad_boundaries(tmp_path, monkeypatch, data, limit, error):
    monkeypatch.setattr(zstdrec, "library", FixtureCompressor)
    source, target = tmp_path / "input", tmp_path / "output"
    source.write_bytes(data)
    with pytest.raises(ArchiveError, match=error):
        zstdrec.restore(source, 0, len(data), target, limit)
