import hashlib

import pytest

from fitunpack import language
from fitunpack.arc import ArchiveError
from fitunpack.postprocess import verify_final_manifest


def test_installs_the_chosen_language_folder(tmp_path):
    (tmp_path / "ita/Docs").mkdir(parents=True)
    (tmp_path / "ita/_Redist").mkdir()
    (tmp_path / "ita/Docs/MSR.txt").write_bytes(b"testo")
    digest = hashlib.md5(b"testo").hexdigest()
    (tmp_path / "ita/_Redist/fitgirl.md5").write_text(f"{digest} *..\\Docs\\msr.txt\n")
    manifest = language.install(tmp_path, "ita", lambda _: None)
    assert manifest == {"Docs/msr.txt": digest}
    assert (tmp_path / "Docs/msr.txt").read_bytes() == b"testo"


def test_reports_the_available_languages(tmp_path):
    (tmp_path / "eng/_Redist").mkdir(parents=True)
    (tmp_path / "eng/_Redist/fitgirl.md5").write_text("")
    with pytest.raises(ArchiveError, match="available: eng"):
        language.listing(tmp_path, "ita")


def test_installer_lists_ignore_letter_case(tmp_path):
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data/main.pak").write_bytes(b"pak")
    report = verify_final_manifest(tmp_path, {"Data/Main.pak": hashlib.md5(b"pak").hexdigest()}, inventory=True)
    assert report.verified
    assert report.extra == ()
