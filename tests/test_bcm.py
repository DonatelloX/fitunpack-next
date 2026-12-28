"""Framing checks of the bundled BCM worker. BCM coding itself has no stored fixture."""

from struct import pack
import subprocess

import pytest

from fitunpack import bcm
from fitunpack.workers import worker


def decode(tmp_path, stream, maximum=1 << 20):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_bytes(b"skip" + stream)
    command = [worker("bcm"), source, "4", str(len(stream)), target, str(maximum)]
    result = subprocess.run(command, capture_output=True)
    return result.returncode, target


def stored(data):
    return pack("<Ii", 0xFFFFFFFF, len(data)) + data


def test_method_name():
    assert bcm.handles("4x4:b64mb:bcm")
    assert not bcm.handles("bcm")
    assert not bcm.handles("4x4:b128mb:rzw")


def test_stored_blocks_are_copied(tmp_path):
    code, target = decode(tmp_path, pack("<I", 0) + stored(b"abc") + stored(b"def"))
    assert code == 0 and target.read_bytes() == b"abcdef"


@pytest.mark.parametrize("stream", [
    pack("<I", 1) + stored(b"abc"),                  # unknown 4x4 version
    pack("<I", 0) + pack("<Ii", 8, 100) + b"BCM!",   # size beyond the stream
    pack("<I", 0) + pack("<Ii", 8, 8) + b"nope!!!!",  # not a BCM block
    pack("<I", 0) + pack("<Ii", 8, 8) + b"BCM!\0\0\0\0",  # truncated model data
    pack("<I", 0) + b"\1\2\3",                       # truncated header
])
def test_damaged_streams_are_rejected(tmp_path, stream):
    code, _ = decode(tmp_path, stream)
    assert code == 1


def test_output_limit(tmp_path):
    code, _ = decode(tmp_path, pack("<I", 0) + stored(b"abc"), maximum=2)
    assert code == 1
