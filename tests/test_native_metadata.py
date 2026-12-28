import zlib

import pytest

from fitunpack.arc import (
    ArchiveEntry,
    ArchiveError,
    MKW_POLYNOMIAL,
    SIGNATURE,
    STANDARD_POLYNOMIAL,
    checksum,
    extract_solid,
    inspect_archive,
)
from .test_arc import archive_bytes as metadata_only_archive_bytes, integer


def record(name, data=b"", *, parent=0, flag=0, size=None, crc=None):
    return dict(name=name, data=data, parent=parent, flag=flag, size=size, crc=crc)


def archive_fixture(
    tmp_path, blocks, *, folders=("",), polynomial=MKW_POLYNOMIAL, trailing=b""
):
    """Extend test_arc's storing control blocks with FreeArc's columnar file records."""
    records = [item for block in blocks for item in block]
    payloads = [b"".join(item["data"] for item in block) for block in blocks]
    payload = b"".join(payloads)
    positions, position = [], 0
    for packed in payloads:
        positions.append(position)
        position += len(packed)
    def strings(values):
        return b"".join(value.encode("utf-8") + b"\0" for value in values)
    directory = (
        integer(len(blocks))
        + b"".join(integer(len(block)) for block in blocks)
        + b"storing\0" * len(blocks)
        + b"".join(integer(len(payload) - start) for start in positions)
        + b"".join(integer(len(packed)) for packed in payloads)
        + integer(len(folders))
        + strings(folders)
        + strings(item["name"] for item in records)
        + b"".join(integer(item["parent"]) for item in records)
        + b"".join(
            integer(len(item["data"]) if item["size"] is None else item["size"])
            for item in records
        )
        + b"\0" * (4 * len(records))  # Modification times precede flags and CRCs.
        + bytes(item["flag"] for item in records)
        + b"".join(
            (
                checksum(item["data"], polynomial)
                if item["crc"] is None
                else item["crc"]
            ).to_bytes(4, "little")
            for item in records
        )
        + trailing
    )
    footer = (
        integer(1)
        + integer(3)
        + b"storing\0"
        + integer(len(directory)) * 3
        + checksum(directory, polynomial).to_bytes(4, "little")
    )
    descriptor = (
        SIGNATURE
        + integer(4)
        + b"storing\0"
        + integer(len(footer)) * 2
        + checksum(footer, polynomial).to_bytes(4, "little")
    )
    archive, solid = tmp_path / "archive.arc", tmp_path / "decoded.solid"
    archive.write_bytes(
        payload
        + directory
        + footer
        + descriptor
        + checksum(descriptor, polynomial).to_bytes(4, "little")
    )
    solid.write_bytes(payload)
    return archive, solid


@pytest.mark.parametrize("polynomial", [STANDARD_POLYNOMIAL, MKW_POLYNOMIAL])
@pytest.mark.parametrize("trailing", [b"", b"\0"])
def test_file_records_and_multiblock_extraction(tmp_path, polynomial, trailing):
    large = bytes(range(256)) * 4097  # Cross the extractor's 1 MiB CRC/read boundary.
    archive, solid = archive_fixture(
        tmp_path,
        [
            [record("empty dir", flag=1), record("not-a-game-name.txt", b"first")],
            [record("資料.bin", large, parent=1), record(".empty", parent=1)],
        ],
        folders=("", "nested\\工具"),
        polynomial=polynomial,
        trailing=trailing,
    )
    info = inspect_archive(archive, file_records=True)
    assert info.polynomial == polynomial
    assert [block.entries for block in info.blocks] == [2, 2]
    assert [(block.offset, block.packed_size) for block in info.blocks] == [
        (0, 5),
        (5, len(large)),
    ]
    assert [entry for block in info.blocks for entry in block.files] == [
        ArchiveEntry("empty dir", 0, True, 0),
        ArchiveEntry("not-a-game-name.txt", 5, False, checksum(b"first", polynomial)),
        ArchiveEntry(
            "nested/工具/資料.bin", len(large), False, checksum(large, polynomial)
        ),
        ArchiveEntry("nested/工具/.empty", 0, False, 0),
    ]
    destination = tmp_path / "fresh"
    extract_solid(archive, solid, destination)
    assert (destination / "empty dir").is_dir()
    assert (destination / "not-a-game-name.txt").read_bytes() == b"first"
    assert (destination / "nested/工具/資料.bin").read_bytes() == large
    assert (destination / "nested/工具/.empty").read_bytes() == b""


def test_metadata_only_fixture_still_supported_by_default(tmp_path):
    path = tmp_path / "metadata-only.arc"
    path.write_bytes(metadata_only_archive_bytes(MKW_POLYNOMIAL))
    assert inspect_archive(path).blocks[0].files == ()
    with pytest.raises(ArchiveError):
        inspect_archive(path, file_records=True)


@pytest.mark.parametrize(
    "name,folder",
    [
        ("../escape", ""),
        ("/absolute", ""),
        ("a/b", ""),
        ("a\\b", ""),
        ("..", ""),
        ("", ""),
        ("C:drive", ""),
        ("file", "../escape"),
        ("file", "..\\escape"),
        ("file", "/absolute"),
        ("file", "C:\\outside"),
        ("file", "safe/../../escape"),
    ],
)
def test_unsafe_paths_rejected_before_extraction(tmp_path, name, folder):
    archive, solid = archive_fixture(
        tmp_path, [[record(name, b"x")]], folders=(folder,)
    )
    with pytest.raises(ArchiveError, match="unsafe FreeArc filename"):
        inspect_archive(archive, file_records=True)
    destination = tmp_path / "output"
    with pytest.raises(ArchiveError):
        extract_solid(archive, solid, destination)
    assert not destination.exists()


@pytest.mark.parametrize(
    "item",
    [
        record("file", parent=1),
        record("file", parent=0xFFFFFFFF),
        record("directory", flag=1, size=1),
        record("file", flag=2),
    ],
)
def test_invalid_file_record_fields(tmp_path, item):
    archive, _ = archive_fixture(tmp_path, [[item]])
    with pytest.raises(ArchiveError, match="invalid FreeArc file metadata"):
        inspect_archive(archive, file_records=True)


@pytest.mark.parametrize("trailing", [b"junk", b"\0\0", b"\0junk"])
def test_unrecognized_file_metadata_extension(tmp_path, trailing):
    archive, _ = archive_fixture(tmp_path, [[record("file")]], trailing=trailing)
    with pytest.raises(ArchiveError, match="unexpected FreeArc file metadata"):
        inspect_archive(archive, file_records=True)


@pytest.mark.parametrize("polynomial", [STANDARD_POLYNOMIAL, MKW_POLYNOMIAL])
def test_bad_crc_removes_only_the_failed_file(tmp_path, polynomial):
    archive, solid = archive_fixture(
        tmp_path,
        [
            [
                record("good", b"keep"),
                record("bad", b"damaged", crc=0),
                record("later", b"not reached"),
            ]
        ],
        polynomial=polynomial,
    )
    destination = tmp_path / "output"
    with pytest.raises(ArchiveError, match="checksum mismatch: bad"):
        extract_solid(archive, solid, destination)
    assert (destination / "good").read_bytes() == b"keep"
    assert sorted(path.name for path in destination.iterdir()) == ["good"]


@pytest.mark.parametrize("kind", ["directory", "file", "symlink", "dangling-symlink"])
def test_existing_destination_refused(tmp_path, kind):
    archive, solid = archive_fixture(tmp_path, [[record("new-file", b"data")]])
    destination, outside = tmp_path / "output", tmp_path / "outside"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"untouched")
    if kind == "directory":
        destination.mkdir()
        (destination / "sentinel").write_bytes(b"untouched")
    elif kind == "file":
        destination.write_bytes(b"untouched")
    else:
        destination.symlink_to(
            outside if kind == "symlink" else tmp_path / "missing",
            target_is_directory=True,
        )
    with pytest.raises(FileExistsError):
        extract_solid(archive, solid, destination)
    assert sorted(path.name for path in outside.iterdir()) == ["sentinel"]
    assert (outside / "sentinel").read_bytes() == b"untouched"
    if kind == "directory":
        assert sorted(path.name for path in destination.iterdir()) == ["sentinel"]
    elif kind == "file":
        assert destination.read_bytes() == b"untouched"
    else:
        assert destination.is_symlink()


@pytest.mark.parametrize("data", [b"ab", b"abcd"])
def test_wrong_solid_length_creates_nothing(tmp_path, data):
    archive, solid = archive_fixture(tmp_path, [[record("file", b"abc")]])
    solid.write_bytes(data)
    destination = tmp_path / "output"
    with pytest.raises(ArchiveError, match="solid stream length"):
        extract_solid(archive, solid, destination)
    assert not destination.exists()


@pytest.mark.parametrize("polynomial", [STANDARD_POLYNOMIAL, MKW_POLYNOMIAL])
def test_incremental_checksum_matches_whole_and_bitwise_reference(polynomial):
    data = bytes(range(256)) + b"123456789\0native CRC"
    reference = 0xFFFFFFFF
    for byte in data:
        reference ^= byte
        for _ in range(8):
            reference = (reference >> 1) ^ (polynomial if reference & 1 else 0)
    expected = reference ^ 0xFFFFFFFF
    assert checksum(data, polynomial) == expected
    for chunk_size in (1, 7, 64, len(data)):
        previous = 0
        for start in range(0, len(data), chunk_size):
            previous = checksum(data[start : start + chunk_size], polynomial, previous)
            assert checksum(b"", polynomial, previous) == previous
        assert previous == expected
    if polynomial == STANDARD_POLYNOMIAL:
        assert expected == zlib.crc32(data)
