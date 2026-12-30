import hashlib
import struct
import zlib

import pytest

from fitunpack import innerpack, oggfsb, postprocess
from fitunpack.arc import ArchiveError

from .test_farc import storing_control_archive

NAME = "sound.bank"
PAYLOAD = b"rebuilt bank"
DIGEST = hashlib.md5(PAYLOAD).hexdigest()


def page(flags, granule, *packets, unfinished=b""):
    lacing = b"".join(b"\xff" * (len(p) // 255) + bytes([len(p) % 255]) for p in packets)
    lacing += b"\xff" * (len(unfinished) // 255)
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, 1, 0, 0, len(lacing))
    return header + lacing + b"".join(packets) + unfinished


def vorbis_stream(channels, setup, *audio_pages):
    identity = b"\x01vorbis" + bytes(4) + bytes([channels]) + struct.pack("<I", 48000) + bytes(14)
    pages = [page(2, 0, identity), page(0, 0, b"\x03vorbis", setup)]
    return b"".join(pages + [page(0, granule, *packets) for granule, packets in audio_pages])


def test_streams_become_one_vorbis_sample(tmp_path):
    source, target = tmp_path / "pack", tmp_path / "out.fsb"
    long_packet = b"L" * 600
    source.write_bytes(
        vorbis_stream(2, b"\x05setup-a", (100, [b"aa", b"bbb"]))
        + vorbis_stream(1, b"\x05setup-b", (70, [long_packet]))
    )
    oggfsb.convert(source, target)
    result = target.read_bytes()
    magic, _, count, sample_bytes, _, data_bytes, mode = struct.unpack_from("<4s6I", result)
    assert (magic, count, mode) == (b"FSB5", 1, 15)
    bits, chunk, crc, table_bytes = struct.unpack_from("<QIII", result, 60)
    # The sample count is the longest stream; channels and CRC are those of the last one.
    assert bits >> 34 == 100 and bits >> 5 & 1 == 0
    assert crc == zlib.crc32(b"\x05setup-b")
    assert list(struct.iter_unpack("<II", result[80:80 + table_bytes])) == [(100, 4), (70, 9)]
    data = result[60 + sample_bytes:]
    expected = b"\2\0aa\3\0bbb" + struct.pack("<H", 600) + long_packet
    assert len(data) == data_bytes and data_bytes % 32 == 0
    assert data == expected + bytes(data_bytes - len(expected))


@pytest.mark.parametrize("content", [b"not ogg at all" * 3, page(2, 0, b"\x01other" + bytes(20))])
def test_other_input_is_rejected(tmp_path, content):
    (tmp_path / "pack").write_bytes(content)
    with pytest.raises(ArchiveError):
        oggfsb.convert(tmp_path / "pack", tmp_path / "out.fsb")


@pytest.fixture
def pack(tmp_path, monkeypatch):
    (tmp_path / innerpack.PACK).write_bytes(b"OggS" * 8)
    (tmp_path / innerpack.PATCH).write_bytes(b"HDIFF")
    monkeypatch.setattr(innerpack, "missing_tools", list)
    monkeypatch.setattr(innerpack, "find_tool", lambda *_args: "hpatchz")
    monkeypatch.setattr(innerpack, "convert", lambda source, target: target.write_bytes(b"FSB5"))

    def patch(command, log, **_kwargs):
        command[-1].write_bytes(
            storing_control_archive(PAYLOAD, PAYLOAD, b"storing", filename=NAME.encode())
        )

    return patch


def rebuild(out, run, digest=DIGEST, names=(NAME,)):
    innerpack.rebuild(out, dict.fromkeys(names, digest), names, run, print)


def test_plan_and_intermediates():
    paths = [innerpack.PACK, innerpack.PATCH, "game.exe"]
    assert postprocess.postprocess_plan("", paths) is postprocess.OPERATIONS["inner_pack"]
    assert postprocess.postprocess_plan("", paths[1:]) is None
    assert postprocess.reconstruction_inputs("", paths) == set(paths[:2])
    assert all(postprocess.is_intermediate(path) for path in paths[:2])


def test_files_are_published_after_matching_the_installer_md5(tmp_path, pack):
    rebuild(tmp_path, pack)
    assert (tmp_path / NAME).read_bytes() == PAYLOAD
    assert (tmp_path / innerpack.PACK).is_file() and (tmp_path / innerpack.PATCH).is_file()
    assert not list((tmp_path / ".fitunpack-native").iterdir())


@pytest.mark.parametrize(("digest", "names", "message"), [
    ("0" * 32, (NAME,), "installer MD5"),
    (DIGEST, (NAME, "absent.bank"), "does not provide"),
])
def test_nothing_is_published_on_failure(tmp_path, pack, digest, names, message):
    with pytest.raises(ArchiveError, match=message):
        rebuild(tmp_path, pack, digest, names)
    assert not (tmp_path / NAME).exists()
    assert not list((tmp_path / ".fitunpack-native").iterdir())
