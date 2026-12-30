"""Rebuild the FSB5 data that an installer's ``fsb.exe`` makes from Ogg Vorbis streams.

The input is a concatenation of Ogg Vorbis streams. The output is one FSB5 file with
a single Vorbis sample: every audio packet of every stream, each after its 16 bit
length, and a seek table with one entry for each audio page. The HDiffPatch file of
the installer expects exactly these bytes.
"""

import mmap
import struct
import zlib

from .arc import ArchiveError, write_all

_HEADER = 60
_VORBIS = 15
_VORBIS_CHUNK = 11
# FSB5 sample rate codes.
_RATES = {8000: 1, 11000: 2, 11025: 3, 16000: 4, 22050: 5, 24000: 6, 32000: 7, 44100: 8, 48000: 9}


def _pages(data):
    """Yield the flags, granule position, lacing values and body offset of each page."""
    position, size = 0, len(data)
    while position < size:
        if size - position < 27 or data[position:position + 4] != b"OggS":
            raise ArchiveError(f"invalid Ogg page at byte {position}")
        flags, granule = data[position + 5], struct.unpack_from("<q", data, position + 6)[0]
        count = data[position + 26]
        lacing = data[position + 27:position + 27 + count]
        body = position + 27 + count
        position = body + sum(lacing)
        if len(lacing) != count or position > size:
            raise ArchiveError("truncated Ogg page")
        yield flags, granule, lacing, body


def convert(source, target, *, on_bytes=None):
    """Write the FSB5 file for the Ogg streams in ``source`` to the new file ``target``."""
    with source.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        _convert(data, target, on_bytes)


def _convert(data, target, on_bytes):
    # An audio page is one with a position: the header pages have none.
    entries = sum(1 for _, granule, lacing, _ in _pages(data) if granule > 0 and min(lacing, default=255) < 255)
    if not entries:
        raise ArchiveError("Ogg input has no audio pages")
    table_bytes = 8 * entries
    chunk_bytes = 8 + table_bytes
    if chunk_bytes >= 1 << 24:
        raise ArchiveError("Ogg input has too many pages for one FSB5 sample")
    sample_bytes = 8 + 4 + chunk_bytes
    sample_bytes += -(_HEADER + sample_bytes) % 16

    table = bytearray()
    layout = None  # channels, rate and setup header CRC: fsb.exe keeps those of the last stream
    packets, partial, length, samples = 0, bytearray(), 0, 0
    buffer = bytearray()
    with target.open("xb", buffering=0) as output:
        output.seek(_HEADER + sample_bytes)
        for flags, granule, lacing, body in _pages(data):
            if flags & 2:
                if partial:
                    raise ArchiveError("Ogg stream ends inside a packet")
                packets = 0
            start, last = body, None
            for value in lacing:
                partial += data[body:body + value]
                body += value
                if value == 255:
                    continue
                if packets == 0:
                    if len(partial) < 16 or partial[:7] != b"\x01vorbis":
                        raise ArchiveError("Ogg stream is not Vorbis")
                    identity = partial[11], struct.unpack_from("<I", partial, 12)[0]
                elif packets == 2:
                    layout = (*identity, zlib.crc32(partial))
                elif packets > 2:
                    if len(partial) > 0xFFFF:
                        raise ArchiveError("Vorbis packet is too long for FSB5")
                    last = length
                    buffer += struct.pack("<H", len(partial))
                    buffer += partial
                    length += len(partial) + 2
                packets += 1
                partial.clear()
            if granule > 0 and last is not None:
                table += struct.pack("<II", granule, last)
                samples = max(samples, granule)
            if len(buffer) >= 1 << 20:
                write_all(output, bytes(buffer))
                buffer.clear()
            if on_bytes:
                on_bytes(body - start)
        if partial or layout is None or len(table) != table_bytes:
            raise ArchiveError("incomplete Ogg Vorbis input")
        channels, rate, crc = layout
        if rate not in _RATES or channels not in (1, 2) or length >= 1 << 32 or samples >= 1 << 30:
            raise ArchiveError("unsupported Vorbis layout for FSB5")
        # fsb.exe always pads, also data that already ends on a 32 byte boundary.
        padding = 32 - length % 32
        buffer += bytes(padding)
        length += padding
        write_all(output, bytes(buffer))

        header = struct.pack("<4s6I", b"FSB5", 1, 1, sample_bytes, 0, length, _VORBIS)
        header += struct.pack("<I", 1) + bytes(_HEADER - len(header) - 4)
        mode = 1 | _RATES[rate] << 1 | (channels - 1) << 5 | samples << 34
        sample = struct.pack("<QIII", mode, chunk_bytes << 1 | _VORBIS_CHUNK << 25, crc, table_bytes)
        sample += table
        output.seek(0)
        write_all(output, header + sample + bytes(sample_bytes - len(sample)))
