"""Permanent fixtures for compression and precompression codecs.

``manifest.json`` lists them, ``sources.py`` regenerates the inputs and
``generate.py`` runs the independent encoders. Tests only read stored files.
"""

import hashlib
import json
from pathlib import Path
import struct
import zipfile

ROOT = Path(__file__).parent
DATA = ROOT / "data"
FIELDS = {
    "name", "file", "kind", "source", "codec_id", "format_version", "encoder_name",
    "encoder_version", "encoder_parameters", "source_sha256", "encoded_sha256",
    "expected_output_sha256", "expected_output_size", "fixture_license",
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load():
    return json.loads((ROOT / "manifest.json").read_text())["fixtures"]


def encoded(fixture):
    return (DATA / fixture["file"]).read_bytes()


def raw_deflate(fixture, data=None):
    """Cut the raw DEFLATE stream out of a fixture, using the container layout only."""
    data = encoded(fixture) if data is None else data
    kind = fixture["kind"]
    if kind == "deflate":
        return data
    if kind == "zlib":
        return data[2:-4]
    if kind == "gzip":
        flags, position = data[3], 10
        if flags & 4:
            position += 2 + struct.unpack_from("<H", data, position)[0]
        for flag in (8, 16):
            if flags & flag:
                position = data.index(b"\0", position) + 1
        return data[position + (2 if flags & 2 else 0):-8]
    if kind == "png":
        position, idat = 8, b""
        while position < len(data):
            size, tag = struct.unpack_from(">I4s", data, position)
            if tag == b"IDAT":
                idat += data[position + 8:position + 8 + size]
            position += size + 12
        return idat[2:-4]
    if kind == "zip":
        with zipfile.ZipFile(DATA / fixture["file"]) as archive:
            (entry,) = archive.infolist()
        names = struct.unpack_from("<HH", data, entry.header_offset + 26)
        start = entry.header_offset + 30 + sum(names)
        return data[start:start + entry.compress_size]
    raise ValueError(f"no raw stream in a {kind} fixture")
