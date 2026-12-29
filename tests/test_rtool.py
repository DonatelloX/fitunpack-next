from struct import pack
from types import SimpleNamespace

import pytest

from fitunpack import compatibility, extract, native, rtool
from fitunpack.arc import ArchiveError, inspect_archive
from fitunpack.rtool import _restore_blocks
from .test_farc import storing_control_archive


def _stage(flags=0):
    method = b"kraken+mermaid"
    header = b"XTL0" + pack("<iB", 2, len(method)) + method
    header += pack("<iiBIiiq", 0, -1, 0, 1, 0, 1, 2)
    records = pack("<BiiiBI", flags, 2, 3, 0, 11, 0x10029)
    records += pack("<BiiiBI", 4, 0, 0, 0, 0, 0)
    return (
        header + pack("<iiq", 0, 2, 3) + records + b"raw"
        + pack("<i", 1) + b"A" + pack("<i", 1) + b"B" + pack("<i", 1) + b"C"
        + pack("<ii", 0, -1)
    )


@pytest.mark.parametrize(("size", "flags", "message"), [
    (7, 0, None),
    (6, 0, "RTool output exceeds"),
    (7, 1, "unsupported RTool record"),
    (7, 2, "truncated nested RTool record"),
])
def test_restore_rtool_duplicate_and_bounds(tmp_path, size, flags, message):
    source = tmp_path / "input.bin"
    data = _stage(flags)
    source.write_bytes(data)
    output = tmp_path / "output.bin"

    def compress(codec, level, data):
        assert (codec, level, data) == (8, 5, b"raw")
        return b"oo"

    with source.open("rb", buffering=0) as stream, output.open("x+b", buffering=0) as target:
        if message:
            with pytest.raises(ArchiveError, match=message):
                _restore_blocks(stream, target, len(data), size, compress)
        else:
            _restore_blocks(stream, target, len(data), size, compress)
            assert output.read_bytes() == b"AooBooC"


def _nested(flags=0, packed=2, size=4):
    record = pack("<BiiiBI", flags, 2, 2, 0, 11, 0x1000A)
    before, after = pack("<I", size) + b"<", b">" + bytes(4)
    literals = pack("<i", len(before)) + before + pack("<i", len(after)) + after
    return pack("<iq", 1, packed) + record + b"in" + literals + pack("<i", -1)


def test_nested_record_is_rebuilt_from_the_inside():
    calls = []

    def compress(codec, level, data):
        calls.append((codec, level, data))
        return data.upper()

    assert rtool._restore_nested(_nested(), compress) == b"<IN>"
    assert calls == [(9, 1, b"in")]


@pytest.mark.parametrize(("data", "message"), [
    (_nested(flags=2), "unsupported nested RTool record: flags=2"),
    (_nested(packed=3), "do not cover the payload"),
    (_nested()[:-6], "truncated nested RTool record"),
    (_nested(size=3), "unsupported nested RTool framing"),
    (_nested() + b"x", "unexpected data after"),
])
def test_unknown_nested_framing_is_refused(data, message):
    with pytest.raises(ArchiveError, match=message):
        rtool._restore_nested(data, lambda codec, level, raw: raw)


def test_pinned_crossworlds_routes_only_the_profile_archive_to_native(tmp_path, monkeypatch):
    profile, other = tmp_path / "fg-01.bin", tmp_path / "fg-02.bin"
    setup = tmp_path / "setup.exe"
    setup.touch()
    profile.write_bytes(storing_control_archive(b"test", b"test", b"xt3d9a+doodle9ka+doodle9ma"))
    other.write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    infos = {path: inspect_archive(path, file_records=True) for path in (profile, other)}
    monkeypatch.setattr(compatibility, "profile_id", lambda _: rtool.SETUP)
    monkeypatch.setattr(extract, "records_from_setup", lambda *_: None)
    monkeypatch.setattr(rtool, "matches", lambda setup_id, info: setup_id == rtool.SETUP and info == infos[profile])
    monkeypatch.setattr(native, "pinned_farc", lambda _: True)
    monkeypatch.setattr(native.oo2rec, "checked_library", lambda _: b"test")

    jobs, _ = extract.plan_jobs(tmp_path, setup, [other, profile], [], [])
    assert {job.archive: job.subdir for job in jobs} == {profile: "data/games", other: ""}
    extraction = SimpleNamespace(automatic=False, farc="farc", setup_id=rtool.SETUP, infos=infos)
    expected = {profile: "native", other: "farc"}
    assert native._Extraction.select_backends(extraction, infos) == expected

    plans = compatibility.archive_plans(
        infos.items(), farc="farc", aliases={}, helper_dir=tmp_path, helper_error=None,
        setup_id=rtool.SETUP, mode="farc",
    )
    assert {archive: selected for archive, selected, _ in plans} == expected
