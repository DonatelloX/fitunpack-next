import hashlib
import struct

import pytest

from fitunpack import litpatch, rtpatch
from fitunpack.arc import ArchiveError
from fitunpack.postprocess import OPERATIONS, postprocess_plan, reconstruction_inputs

ORIGINAL = b"0123456789" * 3
PATCHED = b"01AB456789" + ORIGINAL[10:]


def md5(data):
    return hashlib.md5(data).hexdigest()


def tree(tmp_path):
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data/a.dat").write_bytes(ORIGINAL)
    (tmp_path / "Data/a.dat.x2").write_bytes(struct.pack("<QQB", len(ORIGINAL), 2, 2) + b"AB")
    for language, data in (("eng", PATCHED), ("rus", ORIGINAL)):
        (tmp_path / language / "_Redist").mkdir(parents=True)
        (tmp_path / language / "_Redist/fitgirl.md5").write_text(f"{md5(data)} *..\\Data\\a.dat\n")
    return ["Data/a.dat", "Data/a.dat.x2", "eng/_Redist/fitgirl.md5", "rus/_Redist/fitgirl.md5"]


def test_patches_even_when_one_language_lists_the_original(tmp_path):
    paths = tree(tmp_path)
    assert postprocess_plan(None, paths) is OPERATIONS["literal_patch"]
    assert reconstruction_inputs(None, paths) == {"Data/a.dat.x2"}
    accepted = litpatch.shipped_checksums(tmp_path, paths)
    for _ in range(2):
        litpatch.apply(tmp_path, litpatch.targets(paths), accepted, lambda _: None)
        assert (tmp_path / "Data/a.dat").read_bytes() == PATCHED


@pytest.mark.parametrize("accepted", [{}, {"data/a.dat": {md5(b"other")}}])
def test_leaves_the_file_when_the_result_cannot_be_verified(tmp_path, accepted):
    paths = tree(tmp_path)
    with pytest.raises(ArchiveError):
        litpatch.apply(tmp_path, litpatch.targets(paths), accepted, lambda _: None)
    assert (tmp_path / "Data/a.dat").read_bytes() == ORIGINAL


def test_reports_an_rtpatch_package(tmp_path):
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data/Patch.pak").write_bytes(b"K*\x84\x03")
    assert rtpatch.packages(tmp_path, ["Data/Patch.pak"]) == ["Data/Patch.pak"]


def test_engine_is_accepted_only_by_its_sha256(tmp_path, monkeypatch):
    def extract(command, **_):
        engine = tmp_path / rtpatch.ENGINE
        engine.parent.mkdir(exist_ok=True)
        engine.write_bytes(b"engine")

    monkeypatch.setattr(rtpatch.subprocess, "run", extract)
    with pytest.raises(ArchiveError, match="unknown RTPatch engine"):
        rtpatch._engine("setup.exe", "innoextract", tmp_path)
    monkeypatch.setattr(rtpatch, "ENGINE_SHA256", hashlib.sha256(b"engine").hexdigest())
    assert rtpatch._engine("setup.exe", "innoextract", tmp_path).read_bytes() == b"engine"
