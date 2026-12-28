"""Complete FreeArc archives written by official FreeArc, XTool and SREP from own content."""

import gzip
import hashlib
import json
import os
from pathlib import Path

import pytest

from fitunpack.arc import ArchiveError, _lzma_decoder, inspect_archive
from fitunpack.cli import main
from fitunpack.native import extract_farc_archive
from fitunpack.extract import find_tool

FOLDER = Path(__file__).parent / "xt3u_official"
MANIFEST = json.loads((FOLDER / "manifest.json").read_text())
ARCHIVES = {item["file"].split(".")[0]: item for item in MANIFEST["archives"]}
CURRENT = sorted(name for name in ARCHIVES if name.startswith("079"))
OLD = sorted(set(ARCHIVES) - set(CURRENT))
XDELTA = "073-lz4hc"  # The only archive with xdelta3 corrections, replaced by Zstandard in 0.7.9.
VCDIFF = b"\xd6\xc3\xc4"
STABLE = os.environ.get("FITUNPACK_TEST_FARC")
PATCHED = os.environ.get("FITUNPACK_TEST_FARC_XTL0")
RECON = os.environ.get("FITUNPACK_TEST_RECON")
needs_stable = pytest.mark.skipif(not STABLE, reason="requires farc")
needs_patched = pytest.mark.skipif(not PATCHED, reason="requires farc with the XTL0 generations patch")
needs_recon = pytest.mark.skipif(not RECON, reason="requires fitunpack-recon")


def write(folder, name):
    data = gzip.decompress((FOLDER / ARCHIVES[name]["file"]).read_bytes())
    assert hashlib.sha256(data).hexdigest() == ARCHIVES[name]["sha256"]
    archive = folder / "fg-01.bin"
    archive.write_bytes(data)
    return archive


def hashes(folder):
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in folder.rglob("*")
        if path.is_file() and not path.relative_to(folder).parts[0].startswith(".fitunpack")
    }


def extract(tmp_path, tool, name):
    archive, out = write(tmp_path, name), tmp_path / "out"
    extract_farc_archive(tool, archive, out, inspect_archive(archive, file_records=True), lambda message: None)
    return hashes(out)


def native(tmp_path, monkeypatch, name):
    folder = tmp_path / "source"
    folder.mkdir()
    write(folder, name)
    (folder / "setup.exe").write_bytes(b"synthetic")
    tool = tmp_path / "innoextract"
    tool.write_text(
        "#!/bin/sh\nwhile [ \"$1\" != --output-dir ]; do shift; done\nmkdir -p \"$2/tmp\"\n"
        "printf '[External compressor:xt3u]\\nunpackcmd = xtool.exe decode - -\\n' > \"$2/tmp/arc.ini\"\n"
    )
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    monkeypatch.setenv("FITUNPACK_RECON", RECON)
    if ARCHIVES[name]["method"] != "xt3u" and not find_tool("FITUNPACK_SREP", ["srep"]):
        pytest.skip("requires srep")
    out = tmp_path / "out"
    return main([str(folder), "--native", "--skip-verify", "--no-progress", "-o", str(out)]), out


@pytest.mark.parametrize("name", sorted(ARCHIVES))
def test_metadata_of_official_freearc_is_read(tmp_path, name):
    info = inspect_archive(write(tmp_path, name), file_records=True)
    files = {entry.path for block in info.blocks for entry in block.files if not entry.is_directory}
    assert files == set(MANIFEST["files"])
    assert {block.method for block in info.blocks if block.packed_size} == {ARCHIVES[name]["method"]}


@pytest.mark.parametrize("method", ["lzma:lcx", "lzma:lc8:lp4", "lzma:pb", "lzma:pb99"])
def test_invalid_lzma_parameters_are_refused(method):
    with pytest.raises(ArchiveError, match="unsupported metadata compression"):
        _lzma_decoder(method, 100)


@needs_patched
@pytest.mark.parametrize("name", sorted(ARCHIVES))
def test_patched_farc_restores_both_generations(tmp_path, name):
    assert extract(tmp_path, PATCHED, name) == MANIFEST["files"]


@needs_patched
@pytest.mark.parametrize("offset", [0, 8, 12, 20, 30])  # farc ignores the version at 3.
def test_altered_xdelta_corrections_are_never_published(tmp_path, offset):
    archive = write(tmp_path, XDELTA)
    data = bytearray(archive.read_bytes())
    assert data.count(VCDIFF) == 1
    data[data.index(VCDIFF) + offset] ^= 0x55
    archive.write_bytes(data)
    out = tmp_path / "out"
    with pytest.raises(ArchiveError):
        extract_farc_archive(
            PATCHED, archive, out, inspect_archive(archive, file_records=True), lambda message: None
        )
    assert not out.exists()


def test_zstandard_corrections_are_covered(tmp_path):
    data = write(tmp_path, "079-lz4hc").read_bytes()
    assert b"\x28\xb5\x2f\xfd" in data


@needs_stable
@pytest.mark.parametrize("name", CURRENT)
def test_stable_farc_restores_the_archives_of_xtool_079(tmp_path, name):
    assert extract(tmp_path, STABLE, name) == MANIFEST["files"]


@needs_stable
@pytest.mark.parametrize("name", OLD)
def test_stable_farc_publishes_nothing_from_old_options(tmp_path, name):
    with pytest.raises(ArchiveError):
        extract(tmp_path, STABLE, name)
    assert not (tmp_path / "out").exists()


@needs_recon
@pytest.mark.parametrize("name", CURRENT)
def test_worker_restores_the_archives_of_xtool_079(tmp_path, monkeypatch, name):
    status, out = native(tmp_path, monkeypatch, name)
    assert status == 0
    assert hashes(out) == MANIFEST["files"]


@needs_recon
@pytest.mark.parametrize("name", OLD)
def test_worker_publishes_nothing_from_old_options(tmp_path, monkeypatch, name):
    status, out = native(tmp_path, monkeypatch, name)
    assert status != 0
    assert not hashes(out)
