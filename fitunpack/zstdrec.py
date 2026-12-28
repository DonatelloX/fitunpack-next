"""Restore ZSTDrec's literal spans and recompress its saved Zstandard frames."""

import ctypes
from functools import lru_cache
import os
from pathlib import Path
import struct

from .arc import ArchiveError

MAX_RECORDS = 100_000
MAX_FRAME = 256 << 20
ZSTD_VERSION = 10502


@lru_cache(maxsize=4)
def _load(path):
    lib = ctypes.CDLL(path)
    lib.ZSTD_versionNumber.restype = ctypes.c_uint
    if lib.ZSTD_versionNumber() != ZSTD_VERSION:
        raise ArchiveError("ZSTDrec needs Zstandard 1.5.2 for byte-exact recompression")
    size, ptr = ctypes.c_size_t, ctypes.c_void_p
    lib.ZSTD_compressBound.argtypes = [size]
    lib.ZSTD_compressBound.restype = size
    lib.ZSTD_compress.argtypes = [ptr, size, ptr, size, ctypes.c_int]
    lib.ZSTD_compress.restype = size
    lib.ZSTD_isError.argtypes = [size]
    lib.ZSTD_isError.restype = ctypes.c_uint
    return lib


def library():
    path = os.environ.get("FITUNPACK_ZSTDREC_LIB") or str(
        Path.home() / ".local/libexec/fitunpack-next/zstd-1.5.2/libzstd.so.1.5.2"
    )
    try:
        return _load(path)
    except (OSError, AttributeError) as error:
        raise ArchiveError("missing dependency (ZSTDrec Zstandard 1.5.2, FITUNPACK_ZSTDREC_LIB)") from error


def restore(source, offset, length, target, maximum, *, on_bytes=None):
    lib = library()
    end = offset + length
    with source.open("rb") as control, source.open("rb") as frames, target.open("xb") as out:
        control.seek(offset)

        def read(size):
            if size < 0 or control.tell() + size > end:
                raise ArchiveError("truncated or invalid ZSTDrec record")
            data = control.read(size)
            if len(data) != size:
                raise ArchiveError("truncated ZSTDrec stream")
            return data

        def write(data):
            if out.tell() + len(data) > maximum:
                raise ArchiveError("ZSTDrec output exceeds archive size limit")
            out.write(data)
            if on_bytes:
                on_bytes(len(data))

        def literal():
            remaining, = struct.unpack("<i", read(4))
            if remaining < 0 or remaining > maximum - out.tell() or control.tell() + remaining > end:
                raise ArchiveError("invalid ZSTDrec literal span")
            while remaining:
                data = read(min(remaining, 4 << 20))
                write(data)
                remaining -= len(data)

        while True:
            count, = struct.unpack("<i", read(4))
            if count == -1:
                if control.tell() != end:
                    raise ArchiveError("trailing bytes in ZSTDrec stream")
                return
            if count == 0:
                literal()
                continue
            if not 0 < count <= MAX_RECORDS:
                raise ArchiveError("invalid ZSTDrec record count")
            records = list(struct.iter_unpack("<bi", read(count * 5)))
            size, = struct.unpack("<q", read(8))
            if (
                size != sum(length for _, length in records)
                or control.tell() + size > end
                or any(not 0 < length <= MAX_FRAME or level > 22 for level, length in records)
            ):
                raise ArchiveError("invalid ZSTDrec frame table")
            frames.seek(control.tell())
            control.seek(size, os.SEEK_CUR)
            literal()
            for level, frame_size in records:
                data = frames.read(frame_size)
                if len(data) != frame_size:
                    raise ArchiveError("truncated ZSTDrec frame")
                buffer = ctypes.create_string_buffer(lib.ZSTD_compressBound(frame_size))
                written = lib.ZSTD_compress(buffer, len(buffer), data, frame_size, level)
                if lib.ZSTD_isError(written):
                    raise ArchiveError("ZSTDrec compression failed")
                write(memoryview(buffer).cast("B")[:written])
                literal()
