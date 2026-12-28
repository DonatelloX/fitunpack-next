from struct import pack

import pytest

from fitunpack.arc import ArchiveError
from fitunpack.oo2rec import Prefix, _restore_blocks, inspect_prefix


def test_inspect_literal_prefix_stops_at_first_record_block(tmp_path):
    stage = tmp_path / "stage.bin"
    literal = pack("<ii", 0, 3) + b"raw"
    records = pack("<ibiq", 1, 4, 1024, 5) + b"block"
    stage.write_bytes(literal + records)
    assert inspect_prefix(stage) == Prefix(1, 3, len(literal), 1, 5)


def test_inspect_literal_only_stream(tmp_path):
    stage = tmp_path / "stage.bin"
    stage.write_bytes(pack("<ii", 0, 3) + b"raw" + pack("<i", -1))
    assert inspect_prefix(stage) == Prefix(1, 3, 11, 0, 0)


def test_restore_places_recompressed_records_between_literal_gaps(tmp_path):
    stage = tmp_path / "source.bin"
    output = tmp_path / "output.bin"
    stage.write_bytes(
        pack("<ii", 0, 3) + b"raw"
        + pack("<ibibiq", 2, 4, 2, 7, 3, 5) + b"abcde"
        + pack("<i", 1) + b"L" + pack("<i", 0) + pack("<i", 1) + b"R"
        + pack("<i", -1)
    )
    with stage.open("rb", buffering=0) as source, output.open("xb", buffering=0) as target:
        assert _restore_blocks(source, target, stage.stat().st_size, lambda level, data: bytes([level]) + data) == 2
    assert output.read_bytes() == b"rawL\x04ab\x07cdeR"


@pytest.mark.parametrize(("data", "error"), [
    (b"\x00", "truncated oo2rec field"),
    (pack("<ii", 0, 40), "invalid oo2rec literal size"),
    (pack("<i", -2), "invalid oo2rec record count"),
    (pack("<i", 2**31 - 1), "truncated oo2rec record table"),
    (pack("<ibiq", 1, 4, 1024, 2), "invalid oo2rec payload size"),
    (pack("<i", -1) + b"x", "data follows the oo2rec end marker"),
])
def test_inspect_rejects_malformed_prefix(tmp_path, data, error):
    stage = tmp_path / "stage.bin"
    stage.write_bytes(data)
    with pytest.raises(ArchiveError, match=error):
        inspect_prefix(stage)
