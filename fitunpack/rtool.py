"""Restore the Kraken/Mermaid XTL0 profile declared by RTool."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import io
import os
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory

from ._native.xtool_format import DESCRIPTOR, Reader
from ._native.xtool_scan import block_spans
from .arc import ArchiveError
from .oo2rec import _copy_literal, _write, oodle_compressor
from .safety import metadata_digest
from .workspace import publish


SETUP = "ad150ee6d0e3124d3155cc6d46d2ed16194bf323582ee48cfdd742e334c80415"
# LEGO Horizon Adventures declares the same programs and ships the same Oodle library.
LEGO_HORIZON_SETUP = "a0e53d6b333c3abe84f38f94178a3948f4ac6e9d1da39ba3f419558428638ed3"
# setup sha256 -> metadata digest of the archive that uses the profile
PROFILES = {
    SETUP: "df6db44ec1bc3109c7416e60bf332f2d6678587f55b51a3dd771f167731e5030",
    LEGO_HORIZON_SETUP: "d01afdc640977f08ef59cfa7207f3482677893e84ca3937ad5f124dfba2e194d",
}
METHODS = frozenset({"doodle9ma", "doodle9ka", "xt3d9a"})

# Record flags: the payload is a stream of chunks, or repeats an earlier record.
NESTED, DUPLICATED = 2, 4
MAX_RECORD = 32 << 20


def matches(setup_id, info):
    return setup_id in PROFILES and metadata_digest(info) == PROFILES[setup_id]


def _dedup_table(stream, size):
    reader = Reader(stream, size, budget=8 << 20)
    if reader.read(4) != b"XTL0" or reader.number("<i") != 2:
        raise ArchiveError("unsupported RTool header")
    if reader.short_name()["display"] != "kraken+mermaid" or reader.resources():
        raise ArchiveError("unsupported RTool method or header resources")
    mode, transport = reader.number("<i"), reader.number("<B")
    if mode != -1 or transport != 0:
        raise ArchiveError("unsupported RTool transport or deduplication mode")
    count = reader.number("<I")
    if count > 1_000_000 or count * 8 + 8 > size - stream.tell():
        raise ArchiveError("invalid RTool deduplication table size")
    table = {}
    previous = -1
    for _ in range(count):
        index, uses = reader.number("<i"), reader.number("<i")
        if index <= previous or uses <= 0:
            raise ArchiveError("invalid RTool deduplication table entry")
        table[index] = uses
        previous = index
    reader.skip(8)
    return table


def _compress_record(codec, option, raw, old, compress):
    if codec != 11 or option >> 7 != 0x200 or (option & 7) not in {1, 2}:
        raise ArchiveError(f"unsupported RTool record: codec={codec}, option={option:#x}")
    data = compress(7 + (option & 7), (option >> 3) & 15, raw)
    if len(data) != old:
        raise ArchiveError(f"restored {len(data)} bytes, expected {old}")
    return data


def _restore_nested(data, compress):
    """Rebuild the bytes that a nested record holds, before its own compression.

    The chunks restore to a 4-byte size, that many bytes and four zero bytes.
    Only the sized part is compressed again. Only one level of plain records
    and a single part have been seen; anything else is refused.
    """
    stream = io.BytesIO(data)
    output = bytearray()

    def take(length):
        if not 0 <= length <= len(data) - stream.tell():
            raise ArchiveError("truncated nested RTool record")
        return stream.read(length)

    def number(width):
        return int.from_bytes(take(width), "little", signed=True)

    while (count := number(4)) >= 0:
        if count > 65536:
            raise ArchiveError("nested RTool descriptor limit exceeded")
        packed = number(8)
        descriptors = [DESCRIPTOR.unpack(take(DESCRIPTOR.size)) for _ in range(count)]
        if sum(item[2] for item in descriptors) != packed:
            raise ArchiveError("nested RTool record sizes do not cover the payload")
        records = []
        for flags, old, new, _resource, codec, option in descriptors:
            if flags:
                raise ArchiveError(f"unsupported nested RTool record: flags={flags}")
            records.append(_compress_record(codec, option, take(new), old, compress))
        for index in range(count + 1):
            output += take(number(4))
            if index < count:
                output += records[index]
            if len(output) > MAX_RECORD:
                raise ArchiveError("nested RTool output is too large")
    if stream.tell() != len(data):
        raise ArchiveError("unexpected data after a nested RTool record")
    size = int.from_bytes(output[:4], "little")
    if len(output) != size + 8 or output[-4:] != bytes(4):
        raise ArchiveError("unsupported nested RTool framing")
    return bytes(output[4:-4])


def _records(descriptors, payload):
    for flags, old, new, _resource, codec, option in descriptors:
        yield flags, old, new, codec, option, payload
        payload += new


def _restore_blocks(stream, output, size, expected, compress, map_records=map, progress=None):
    dedup = _dedup_table(stream, size)
    originals = {}
    index = 0

    def restore_record(record):
        flags, old, new, codec, option, offset = record
        if flags == DUPLICATED and new == 0:
            return None
        if flags not in (0, NESTED):
            raise ArchiveError(f"unsupported RTool record: flags={flags}, codec={codec}, option={option:#x}")
        if not 0 < new <= MAX_RECORD:
            raise ArchiveError("unsupported RTool Oodle record size")
        raw = os.pread(stream.fileno(), new, offset)
        if len(raw) != new:
            raise ArchiveError("truncated RTool Oodle record")
        try:
            if flags == NESTED:
                raw = _restore_nested(raw, compress)
            return _compress_record(codec, option, raw, old, compress)
        except ArchiveError as error:
            raise ArchiveError(f"RTool record at {offset}: {error}") from error

    for descriptors, payload, packed, literals in block_spans(stream, size):
        end = stream.tell()
        if sum(item[2] for item in descriptors) != packed:
            raise ArchiveError("RTool record sizes do not cover the block payload")
        restored = map_records(restore_record, _records(descriptors, payload))
        for descriptor, data, (offset, gap) in zip(descriptors, restored, literals):
            _flags, old, _new, _resource, _codec, option = descriptor
            stream.seek(offset)
            if gap + old > expected - output.tell():
                raise ArchiveError("RTool output exceeds the FreeArc archive size")
            _copy_literal(stream, output, gap)
            start = output.tell()
            if data is None:
                try:
                    prior, length, uses = originals[option]
                except KeyError as error:
                    raise ArchiveError(f"unavailable RTool duplicate {option}") from error
                if length > expected - start:
                    raise ArchiveError("RTool duplicate exceeds the FreeArc archive size")
                if index in dedup:
                    raise ArchiveError("RTool duplicate is referenced as an original")
                if uses == 1:
                    del originals[option]
                else:
                    originals[option] = (prior, length, uses - 1)
                data = os.pread(output.fileno(), length, prior)
                if len(data) != length:
                    raise ArchiveError("truncated restored RTool duplicate")
            elif uses := dedup.pop(index, 0):
                originals[index] = (start, old, uses)
            _write(output, data)
            index += 1
        offset, gap = literals[-1]
        if gap > expected - output.tell():
            raise ArchiveError("RTool output exceeds the FreeArc archive size")
        stream.seek(offset)
        _copy_literal(stream, output, gap)
        stream.seek(end)
        if progress:
            progress(end, output.tell())
    if dedup or originals:
        raise ArchiveError("incomplete RTool deduplication references")
    if output.tell() != expected:
        raise ArchiveError(f"RTool restored {output.tell()} bytes, expected {expected}")


def restore(source, destination, library, expected, *, threads=1, progress=None):
    with TemporaryDirectory(prefix="stage-decoder-rtool-", dir=destination.parent) as tmp:
        temporary = Path(tmp)
        staged = temporary / "stage.bin"
        available = SimpleQueue()
        with ExitStack() as stack:
            for index in range(threads):
                directory = temporary / str(index)
                directory.mkdir()
                available.put(stack.enter_context(oodle_compressor(library, directory)))

            def compress(codec, level, data):
                worker = available.get()
                try:
                    return worker(codec, level, data)
                finally:
                    available.put(worker)

            with source.open("rb", buffering=0) as stream, staged.open("x+b", buffering=0) as output:
                size = stream.seek(0, 2)
                stream.seek(0)
                with ThreadPoolExecutor(max_workers=threads) as pool:
                    _restore_blocks(stream, output, size, expected, compress, pool.map, progress)
        publish(staged, destination)
