import lzma
import zlib

import pytest

from fitunpack.arc import (
    ArchiveError,
    MAX_METADATA,
    MKW_POLYNOMIAL,
    Reader,
    SIGNATURE,
    STANDARD_POLYNOMIAL,
    checksum,
    inspect_archive,
)
from fitunpack.cli import main
from fitunpack.extract import ExtractError, Job, run_archive


def integer(value):
    for size in range(1, 9):
        if value < 1 << (7 * size):
            return ((value << size) | ((1 << (size - 1)) - 1)).to_bytes(size, "little")
    return b"\xff" + value.to_bytes(8, "little")


def archive_bytes(polynomial, compressed=False, oversized=False, bad_range=False):
    payload = b"payload"
    method = b"srep:m3yf+magic2\0"
    directory = (
        integer(1)
        + integer(1)
        + method
        + integer(len(payload) + int(bad_range))
        + integer(len(payload))
    )
    footer = (
        integer(1)
        + integer(3)
        + b"storing\0"
        + integer(len(directory))
        + integer(MAX_METADATA + 1 if oversized else len(directory))
        + integer(len(directory))
        + checksum(directory, polynomial).to_bytes(4, "little")
    )
    if compressed:
        packed = lzma.compress(
            footer,
            format=lzma.FORMAT_RAW,
            filters=[
                {
                    "id": lzma.FILTER_LZMA1,
                    "dict_size": 1 << 20,
                    "lc": 3,
                    "lp": 0,
                    "pb": 2,
                }
            ],
        )
        method = b"lzma:mfbt4:d1m\0"
    else:
        packed, method = footer, b"storing\0"
    descriptor = (
        SIGNATURE
        + integer(4)
        + method
        + integer(len(footer))
        + integer(len(packed))
        + checksum(footer, polynomial).to_bytes(4, "little")
    )
    return (
        payload
        + directory
        + packed
        + descriptor
        + checksum(descriptor, polynomial).to_bytes(4, "little")
    )


@pytest.mark.parametrize(
    "value", [0, 127, 128, 16383, 16384, 1 << 28, 1 << 49, (1 << 64) - 1]
)
def test_variable_integer(value):
    assert Reader(integer(value)).integer() == value


def test_standard_checksum():
    assert (
        checksum(b"123456789", STANDARD_POLYNOMIAL)
        == zlib.crc32(b"123456789")
        == 0xCBF43926
    )


@pytest.mark.parametrize(
    "descriptor",
    [
        "41724301086c7a6d613a6d666274343a64316d00687ed6ff24f056c08df5",
        "41724301086c7a6d613a6d666274343a64316d00647ac3158af5d9ffaff7",
        "41724301086c7a6d613a6d666274343a64316d006278978bbbf54403d9f1",
    ],
)
def test_observed_repack_descriptor_checksums(descriptor):
    data = bytes.fromhex(descriptor)
    assert checksum(data[:-4], MKW_POLYNOMIAL) == int.from_bytes(data[-4:], "little")
    assert checksum(data[:-4], STANDARD_POLYNOMIAL) != int.from_bytes(
        data[-4:], "little"
    )


@pytest.mark.parametrize("polynomial", [STANDARD_POLYNOMIAL, MKW_POLYNOMIAL])
@pytest.mark.parametrize("compressed", [False, True])
def test_native_metadata(tmp_path, polynomial, compressed):
    path = tmp_path / "fg-01.bin"
    path.write_bytes(archive_bytes(polynomial, compressed))
    info = inspect_archive(path)
    assert info.polynomial == polynomial
    assert len(info.blocks) == 1
    block = info.blocks[0]
    assert (block.entries, block.offset, block.packed_size, block.method) == (
        1,
        0,
        7,
        "srep:m3yf+magic2",
    )


@pytest.mark.parametrize(
    "offset,match",
    [
        (-1, "checksum"),
        (8, "control block.*checksum"),
    ],
)
def test_corruption_rejected(tmp_path, offset, match):
    data = bytearray(archive_bytes(MKW_POLYNOMIAL))
    data[offset] ^= 1
    path = tmp_path / "fg-01.bin"
    path.write_bytes(data)
    with pytest.raises(ArchiveError, match=match):
        inspect_archive(path)


@pytest.mark.parametrize(
    "options,match",
    [
        ({"oversized": True}, "oversized"),
        ({"bad_range": True}, "data block range"),
    ],
)
def test_untrusted_metadata_bounds(tmp_path, options, match):
    path = tmp_path / "fg-01.bin"
    path.write_bytes(archive_bytes(MKW_POLYNOMIAL, **options))
    with pytest.raises(ArchiveError, match=match):
        inspect_archive(path)


@pytest.mark.parametrize("data", [b"", b"\xff", b"\x01", b"\x7f\0"])
def test_truncated_integer(data):
    with pytest.raises(ArchiveError, match="truncated"):
        Reader(data).integer()


def test_inspection_never_launches_tools(tmp_path, monkeypatch, capsys):
    (tmp_path / "fg-01.bin").write_bytes(archive_bytes(MKW_POLYNOMIAL, compressed=True))
    (tmp_path / "setup.exe").write_bytes(b"MZ")
    monkeypatch.setattr(
        "subprocess.run", lambda *a, **kw: pytest.fail("unexpected subprocess")
    )
    out = tmp_path / "output"
    assert (
        main([str(tmp_path), "--inspect-archives", "--skip-verify", "-o", str(out)])
        == 0
    )
    assert not out.exists()
    text = capsys.readouterr().out
    assert "srep:m3yf+magic2" in text and "Payloads were not decoded" in text


def test_custom_crc_extraction_error_explains_codec_blocker(tmp_path, monkeypatch):
    from types import SimpleNamespace

    path = tmp_path / "fg-01.bin"
    path.write_bytes(archive_bytes(MKW_POLYNOMIAL))
    tool = tmp_path / "unarc"
    tool.write_bytes(b"#!/bin/sh\n")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: SimpleNamespace(
            returncode=1,
            stdout="ERROR: archive structure corrupted (descriptor failed CRC check)",
        ),
    )
    with pytest.raises(ExtractError, match=r"custom CRC.*srep:m3yf\+magic2"):
        run_archive(str(tool), Job(path), tmp_path / "out", lambda message: None)
