import struct

import pytest

from fitunpack.filters import undelta


def block(payload, tables=()):
    # Delta.cpp emits three separate uint32 arrays: skips, types, row counts.
    return (
        struct.pack("<II", len(payload), 4 * len(tables))
        + b"".join(
            struct.pack("<I", table[column]) for column in range(3) for table in tables
        )
        + payload
    )


def test_unfiltered_block_and_empty_stream():
    payload = bytes(range(256)) + b"unmodified\0bytes"
    assert undelta(block(payload)) == payload
    assert undelta(b"") == b""


def test_adjacent_mutable_columns_propagate_little_endian_carry():
    # Original uint16 values: 254, 258, 1, 65535; modulo-65536 deltas follow.
    encoded = bytes.fromhex("fe00 0400 fffe feff")
    assert undelta(block(encoded, [(0, 4, 4)])) == bytes.fromhex("fe00 0201 0100 ffff")


def test_fixed_column_is_unreordered_before_mutable_deltas():
    # kind=0b101: width2, fixed column0. Wire order is ABC then 250,+10,+251.
    assert undelta(block(b"ABC\xfa\x0a\xfb", [(0, 5, 3)])) == b"A\xfaB\x04C\xff"


def test_fixed_column_breaks_the_carry_chain():
    # Width3, fixed middle column: low-byte overflow must not reach column2.
    encoded = bytes.fromhex("4142 fe09 0401")
    assert undelta(block(encoded, [(0, 10, 2)])) == bytes.fromhex("fe4109 02420a")


def test_all_fixed_columns_are_unchanged():
    assert undelta(block(b"ABCDEF", [(0, 7, 3)])) == b"ABCDEF"


def test_multiple_tables_use_skips_relative_to_previous_table_end():
    encoded = b"!" + bytes.fromhex("fe00 0400") + b"gap" + b"AB\xfa\x0a" + b"?"
    expected = b"!" + bytes.fromhex("fe00 0201") + b"gap" + b"A\xfaB\x04" + b"?"
    assert undelta(block(encoded, [(1, 4, 2), (3, 5, 2)])) == expected


def test_multiple_blocks_reset_table_position_and_delta_history():
    first = block(bytes.fromhex("fe00 0400"), [(0, 4, 2)])
    second = block(bytes.fromhex("0100 0200"), [(0, 4, 2)])
    assert undelta(first + block(b"literal") + second) == bytes.fromhex(
        "fe00 0201"
    ) + b"literal" + bytes.fromhex("0100 0300")


def test_every_nonempty_truncated_prefix_is_rejected():
    encoded = block(b"ABC\xfa\x0a\xfb", [(0, 5, 3)])
    for end in range(1, len(encoded)):
        with pytest.raises(ValueError, match="truncated"):
            undelta(encoded[:end])


@pytest.mark.parametrize(
    "size,table_size", [(0, 0), (8 * 1024 * 1024 + 1, 0), (1, 1), (1, 0xFFFFFFFF)]
)
def test_invalid_block_sizes_and_table_byte_counts(size, table_size):
    with pytest.raises(ValueError, match="invalid delta block size"):
        undelta(struct.pack("<II", size, table_size))


def test_claimed_table_count_requires_all_three_arrays():
    malformed = struct.pack("<II", 1, 8) + struct.pack("<III", 0, 2, 1) + b"x"
    with pytest.raises(ValueError, match="truncated delta table/block"):
        undelta(malformed)


@pytest.mark.parametrize(
    "table",
    [
        (0, 0, 1),
        (0, 1, 1),
        (0, 1 << 31, 1),  # Invalid widths.
        (0, 4, 0),
        (0, 4, 0xFFFFFFFF),  # Invalid row counts/ranges.
        (3, 4, 1),
        (0xFFFFFFFF, 4, 1),
        (0, 4, 3),
    ],
)
def test_invalid_table_types_counts_and_ranges(table):
    with pytest.raises(ValueError, match="invalid delta table range/type"):
        undelta(block(b"abcd", [table]))


def test_trailing_incomplete_block_is_not_ignored():
    with pytest.raises(ValueError, match="truncated delta block header"):
        undelta(block(b"ok") + b"\0")


def test_stage_with_unexpected_output_size_is_named(tmp_path, monkeypatch, capsys):
    from fitunpack import compatibility
    from fitunpack.cli import main
    from .test_farc import storing_control_archive

    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: None)
    tool = tmp_path / "innoextract"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    (tmp_path / "setup.exe").write_bytes(b"setup")
    archive = tmp_path / "fg-01.bin"
    args = [str(tmp_path), "--skip-verify", "-o", str(tmp_path / "out")]
    archive.write_bytes(storing_control_archive(block(b"short"), b"longer", b"delta"))
    assert main(args) == 3
    assert "delta produced 5 bytes, expected 6" in capsys.readouterr().err
    packed = block(b"exact!")
    archive.write_bytes(storing_control_archive(packed, b"exact!", b"delta"))
    assert main(args) == 0
    assert f"delta {len(packed)} -> 6 bytes" in capsys.readouterr().out
