import os
import shutil
import struct

import pytest

from fitunpack.arc import ArchiveError
from fitunpack.recompress import RECOMPRESSORS, recompress


@pytest.mark.skipif(not shutil.which("g++") or os.name != "posix", reason="Linux C++ worker")
def test_yaz0_level1_emits_fixed_tokens_and_repeats_byte_exactly(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"ABCABCABC")
    first = tmp_path / "first.szs"
    second = tmp_path / "second.szs"
    recompress("yaz0-level1", source, first)
    recompress("yaz0-level1", source, second)
    expected = b"Yaz0" + struct.pack(">III", 9, 0, 0) + b"\xe0ABC\x40\x02"
    assert first.read_bytes() == second.read_bytes() == expected
    source.write_bytes(b"changed")
    with pytest.raises(ArchiveError, match="recompression failed"):
        recompress("yaz0-level1", source, first)
    assert first.read_bytes() == expected


def test_recompression_input_limit_is_checked_before_workers(tmp_path):
    source = tmp_path / "oversized.fgu"
    with source.open("wb") as stream:
        stream.truncate(RECOMPRESSORS["yaz0-level1"].max_input + 1)
    target = tmp_path / "output.szs"
    with pytest.raises(ArchiveError, match="input exceeds"):
        recompress("yaz0-level1", source, target)
    assert not target.exists()


@pytest.mark.skipif(not shutil.which("g++") or os.name != "posix", reason="Linux C++ worker")
def test_serialized_sarc_round_trips_against_golden_yaz0(tmp_path):
    source = tmp_path / "synthetic.sarc"
    # A little-endian SARC containing synthetic.bin with 300 'Z' bytes.
    source.write_bytes(
        bytes.fromhex(
            "534152431400fffe740100004800000000010000534641540c00010065000000"
            "8ada42ce00000001000000002c01000053464e5408000000"
        )
        + b"synthetic.bin\0\0\0" + b"Z" * 300
    )
    target = tmp_path / "synthetic.szs"
    recompress("yaz0-level1", source, target)
    # This stream was independently decoded to the original SARC by oead.
    assert target.read_bytes() == bytes.fromhex(
        "59617a30000001740000000000000000ff534152431400fffefc740100004800"
        "10001007fa534641540c100865100ff78ada42ce401500002c77301b4e540810"
        "2773796eff7468657469632e62d0696e10375a0000ff00ff08"
    )
