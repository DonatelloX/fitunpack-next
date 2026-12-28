"""Static installer inventory and the component registry."""

import hashlib
import json
import os
from pathlib import Path
import random
import shutil

import pytest

from fitunpack import compatibility, components, pe
from fitunpack.cli import main
from fitunpack.status import Status, names
from .pe_builder import build

REAL = os.environ.get("FITUNPACK_TEST_INSTALLER")
STRINGS = {
    "ProductName": "xtool", "FileDescription": "Worker", "FileVersion": "9.9",
    "LegalCopyright": "Nobody", "CompanyName": "Tests",
}
INI = """[External compressor:alpha, beta]
header = 0
unpackcmd = "sub\\worker.exe" decode - - <stdin> <stdout>
[External compressor:gamma]
packcmd = other.exe
broken line without a value
"""


@pytest.fixture
def installer(tmp_path, monkeypatch):
    """Make a setup file whose fake innoextract serves the given files."""
    monkeypatch.setenv("FITUNPACK_FARC", str(tmp_path / "none"))

    def make(files, sizes=None):
        content = tmp_path / "content"
        for name, data in files.items():
            path = content / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        listing = "".join(
            f' - "{name}" ({(sizes or {}).get(name, f"{len(data)} B")})\n' for name, data in files.items()
        )
        (tmp_path / "listing").write_text(listing)
        tool = tmp_path / "innoextract"
        tool.write_text(f"""#!/bin/sh
echo "$@" >> {tmp_path}/calls
case "$*" in *--list*) cat {tmp_path}/listing; exit 0;; esac
while [ $# -gt 0 ]; do [ "$1" = --output-dir ] && out=$2; shift; done
cp -r {content}/. "$out"
""")
        tool.chmod(0o755)
        monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
        folder = tmp_path / "source"
        folder.mkdir(exist_ok=True)
        (folder / "setup.exe").write_bytes(b"x" * 100 + b"Inno Setup Setup Data (6.0.0) (u)")
        return folder
    return make


def test_pe_description():
    image = pe.parse(build(
        imports=["KERNEL32.dll", "cls.dll"], strings=STRINGS, number=(1, 2, 3, 4), dll=True, signed=True,
    ))
    assert (image.format, image.architecture, image.is_dll) == ("PE32+", "x86-64", True)
    assert image.file_version == "1.2.3.4" and image.strings == STRINGS
    assert image.imports == ["cls.dll", "KERNEL32.dll"] and image.signature == "PRESENT_NOT_VERIFIED"
    plain = pe.parse(build(machine=0x14C))
    assert (plain.format, plain.architecture, plain.signature) == ("PE32", "x86", "ABSENT")
    assert pe.parse(build(machine=0xAA64)).architecture == "ARM64"


def test_damaged_images_fail_cleanly():
    data, rng = build(imports=["a.dll"] * 3, strings=STRINGS, signed=True), random.Random(4)
    for size in range(0, len(data), 7):
        try:
            pe.parse(data[:size])
        except pe.PEError:
            pass
    for _ in range(3000):
        broken = bytearray(data)
        for _ in range(rng.randrange(1, 6)):
            broken[rng.randrange(len(broken))] = rng.randrange(256)
        try:
            pe.parse(bytes(broken))
        except pe.PEError:
            pass


def test_registry_is_complete_and_consistent():
    known = components.components()
    assert len({item.sha256 for item in known}) == len(known) > 50
    families = components.registry()["families"]
    programs = {item["id"] for item in components.registry()["backends"]}
    for family, details in families.items():
        assert details["validation_status"] in names(Status), family
        assert details["license"], family
        for backend in details["compatible_backend"]:
            assert backend.split(":")[0] in programs | {"native"}, family
        assert details["compatible_backend"] or details["validation_status"] not in {
            Status.SUPPORTED, Status.REAL_SAMPLE_VALIDATED, Status.SYNTHETICALLY_VALIDATED,
        }, family
    for item in known:
        assert len(item.sha256) == 64 and item.architecture in pe.MACHINES.values()
        assert components.identify("any name", item.sha256) == ("SHA256", item)
    # The pins of the native workers and the registry must describe the same files.
    from fitunpack.native import PINS
    assert set(PINS.values()) <= {item.sha256 for item in known}


def test_a_file_name_is_not_an_identity():
    image = pe.parse(build())
    match, component = components.identify("XTool.exe", "0" * 64, image)
    assert match == "FILENAME_ONLY" and component.family == "xtool"
    assert not component.sha256 and not component.file_version and not component.upstream_revision
    renamed = pe.parse(build(strings=STRINGS))
    assert components.identify("worker.exe", "0" * 64, renamed)[0] == "DECLARED_PRODUCT"
    assert components.identify("xtool.exe", "0" * 64) == ("NONE", None)
    assert components.identify("other.exe", "0" * 64, image) == ("NONE", None)


def test_inventory_and_reports(installer, tmp_path, capsys):
    worker = build(strings=STRINGS, imports=["KERNEL32.dll"])
    folder = installer({
        "tmp/sub/worker.exe": worker, "tmp/xtool.exe": build(), "app/odd.dat": build(dll=True),
        "tmp/arc.ini": INI.encode("utf-8-sig"), "tmp/logo.bmp": b"BM", "tmp/blob.dat": b"\1\2",
    })
    before = {path: path.stat().st_mtime_ns for path in folder.rglob("*")}
    report = tmp_path / "report.json"
    assert main([
        str(folder), "--inspect-installer", "--component-report", "--report-json", str(report),
    ]) == 0
    text = capsys.readouterr().out
    assert "INSTALLER COMPONENT REPORT" in text and "Automatic selection: DISABLED" in text
    data = json.loads(report.read_text())["installer"]
    files = {item["path"]: item for item in data["files"]}
    kinds = {path: item["kind"] for path, item in files.items()}
    assert kinds == {
        "tmp/sub/worker.exe": "EXECUTABLE", "tmp/xtool.exe": "EXECUTABLE", "app/odd.dat": "LIBRARY",
        "tmp/arc.ini": "CONFIGURATION", "tmp/logo.bmp": "RESOURCE", "tmp/blob.dat": "UNKNOWN",
    }
    entry = files["tmp/sub/worker.exe"]
    assert entry["sha256"] == hashlib.sha256(worker).hexdigest() and entry["size"] == len(worker)
    assert entry["methods"] == ["alpha", "beta"] and entry["match"] == "DECLARED_PRODUCT"
    for path in ("tmp/sub/worker.exe", "tmp/xtool.exe"):
        assert files[path]["decision"]["binary_compatibility"] == "NOT_VALIDATED"
    assert set(data["method_commands"]) == {"alpha", "beta", "gamma"}
    assert data["setup_version"] == "Inno Setup Setup Data (6.0.0) (u)"
    assert before == {path: path.stat().st_mtime_ns for path in folder.rglob("*")}
    # An existing report is never replaced.
    assert main([str(folder), "--component-report", "--report-json", str(report)]) == 2


def test_known_file_reports_its_evidence(installer, monkeypatch, capsys):
    data = build(machine=0x14C)
    details = components.registry()["families"]["preflate"]
    record = components._component("preflate", details, {
        "filename": "x.dll", "sha256": hashlib.sha256(data).hexdigest(), "file_version": "0.3.5",
    })
    monkeypatch.setattr(components, "_by_digest", lambda: {record.sha256: record})
    folder = installer({"tmp/renamed.exe": data})
    assert main([str(folder / "setup.exe"), "--component-report", "--report-json", "-"]) == 0
    (item,) = json.loads(capsys.readouterr().out)["installer"]["files"]
    assert item["match"] == "SHA256" and item["component"]["file_version"] == "0.3.5"
    assert item["decision"]["binary_compatibility"] == Status.SYNTHETICALLY_VALIDATED
    assert item["decision"]["automatic_selection"] == "DISABLED"


def test_large_files_are_listed_but_not_extracted(installer, tmp_path):
    folder = installer({"app/game.dat": b"1", "tmp/a.exe": build()}, {"app/game.dat": "9.5 GiB"})
    result = components.inspect_installer(folder / "setup.exe")
    assert {item.path: item.kind for item in result.files} == {
        "app/game.dat": "NOT_INSPECTED", "tmp/a.exe": "EXECUTABLE",
    }
    assert "exceed the inspection limits" in result.warnings[-1]
    extraction = (tmp_path / "calls").read_text().splitlines()[-1]
    assert "--include tmp/a.exe" in extraction and "game.dat" not in extraction


def test_links_in_the_extracted_tree_are_not_followed(installer, tmp_path):
    folder = installer({"tmp/a.exe": build()})
    target = tmp_path / "content/tmp/a.exe"
    shutil.move(target, tmp_path / "outside")
    target.symlink_to(tmp_path / "outside")
    tool = tmp_path / "innoextract"
    tool.write_text(tool.read_text().replace("cp -r", "cp -a"))
    (item,) = components.inspect_installer(folder / "setup.exe").files
    assert item.kind == "NOT_INSPECTED" and not item.sha256


def test_errors_are_explained(tmp_path, monkeypatch, capsys):
    assert main([str(tmp_path), "--inspect-installer"]) == 2
    assert "no setup.exe" in capsys.readouterr().err
    setup = tmp_path / "setup.exe"
    setup.write_bytes(b"Inno Setup Setup Data (9.9.9)")
    tool = tmp_path / "innoextract"
    tool.write_text("#!/bin/sh\necho 'Warning: Unexpected setup data version: 9.9.9' >&2\nexit 1\n")
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    assert main([str(setup), "--component-report"]) == 2
    error = capsys.readouterr().err
    assert "(9.9.9)" in error and "newer than the installed innoextract" in error
    for arguments in (["--inspect-installer"], [str(setup), "--report-json", "x"]):
        with pytest.raises(SystemExit):
            main(arguments)


def test_backend_report_needs_no_folder(tmp_path, monkeypatch, capsys):
    broken = tmp_path / "fitunpack-freearc"
    broken.write_text("#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_FREEARC", str(broken))
    monkeypatch.setenv("FITUNPACK_FARC", str(tmp_path / "none"))
    assert main(["--backend-report", "--report-json", "-"]) == 0
    found = {item["id"]: item for item in json.loads(capsys.readouterr().out)["backends"]}
    assert found["fitunpack-freearc"]["state"] == "INCOMPATIBLE"
    assert found["farc"]["state"] == "NOT_INSTALLED"
    assert main(["--backend-report"]) == 0
    assert "Linux ARM64: " in capsys.readouterr().out


def test_arc_ini_commands_are_only_parsed():
    assert components.method_commands("not an ini [") == {}
    assert components.program_of('"C:\\x y\\Tool.EXE" d -') == "tool.exe"
    assert components.program_of('"unbalanced') in {"", "unbalanced"}
    assert compatibility.CODECS["xt"].experimental


@pytest.mark.skipif(not REAL, reason="set FITUNPACK_TEST_INSTALLER to a public Inno Setup installer")
def test_real_installer():
    result = components.inspect_installer(Path(REAL))
    programs = [item for item in result.files if item.image]
    assert programs and all(item.sha256 and item.image.architecture for item in programs)
    assert not any(item.kind == "NOT_INSPECTED" for item in result.files)
