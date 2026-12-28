import hashlib
import os
import stat
import sys
from pathlib import Path

import pytest

from fitunpack.cli import main
from fitunpack.scan import scan
from fitunpack.verify import parse_checksum_file, verify


def make_repack(tmp_path: Path, corrupt: bool = False) -> Path:
    root = tmp_path / "repack"
    (root / "MD5").mkdir(parents=True)
    (root / "setup.exe").write_bytes(b"MZ-not-a-real-installer")
    lines = []
    for i in (1, 2, 10):
        data = os.urandom(2048)
        name = f"fg-{i:02d}.bin"
        (root / name).write_bytes(data)
        lines.append(f"{hashlib.md5(data).hexdigest()} *{name}")
    (root / "fg-selective-english.bin").write_bytes(b"lang")
    lines.append(f"{hashlib.md5(b'lang').hexdigest()} *fg-selective-english.bin")
    (root / "MD5" / "fitgirl-bins.md5").write_text("\n".join(lines) + "\n")
    if corrupt:
        with open(root / "fg-02.bin", "r+b") as f:
            f.seek(100)
            f.write(b"\x00\x00\x00\x00")
    return root


def fake_unarc(tmp_path: Path) -> Path:
    """A stand-in extractor that records its invocations and creates a file in -dp dir."""
    script = tmp_path / "fake_unarc.py"
    script.write_text(
        "#!%s\nimport sys, pathlib\n"
        "dp = [a[3:] for a in sys.argv if a.startswith('-dp')][0]\n"
        "name = pathlib.Path(sys.argv[-1]).name\n"
        "pathlib.Path(dp, name + '.out').write_text('extracted')\n" % sys.executable
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_scan_finds_parts(tmp_path):
    r = scan(make_repack(tmp_path))
    assert r.setup is not None
    assert [p.name for p in r.bins] == [
        "fg-01.bin",
        "fg-02.bin",
        "fg-10.bin",
    ]  # natural order
    assert [p.name for p in r.selective] == ["fg-selective-english.bin"]
    assert len(r.checksum_files) == 1


def test_parse_md5_and_sfv(tmp_path):
    m = tmp_path / "a.md5"
    m.write_text("d41d8cd98f00b204e9800998ecf8427e *dir\\file.bin\n")
    e = parse_checksum_file(m)[0]
    assert (e.name, e.algo) == ("file.bin", "md5")
    s = tmp_path / "a.sfv"
    s.write_text("; comment\nfile.bin 0000ABCD\n")
    e = parse_checksum_file(s)[0]
    assert (e.name, e.algo, e.expected) == ("file.bin", "crc32", "0000abcd")


def test_verify_ok_and_detects_corruption(tmp_path):
    good = scan(make_repack(tmp_path / "g"))
    assert all(r.ok for r in verify(good.root, good.checksum_files, progress=False))
    bad = scan(make_repack(tmp_path / "b", corrupt=True))
    failed = [
        r for r in verify(bad.root, bad.checksum_files, progress=False) if not r.ok
    ]
    assert [r.name for r in failed] == ["fg-02.bin"]


def test_verify_reports_missing(tmp_path):
    r = scan(make_repack(tmp_path))
    (r.root / "fg-10.bin").unlink()
    failed = [x for x in verify(r.root, r.checksum_files, progress=False) if not x.ok]
    assert failed[0].name == "fg-10.bin" and failed[0].detail == "missing"


def test_cli_blocks_extraction_on_corruption(tmp_path, monkeypatch):
    root = make_repack(tmp_path, corrupt=True)
    monkeypatch.setenv("FITUNPACK_UNARC", str(fake_unarc(tmp_path)))
    out = tmp_path / "out"
    assert main([str(root), "-o", str(out)]) == 1
    assert not out.exists() or not any(out.iterdir())


def test_cli_extracts_and_selects_optional(tmp_path, monkeypatch):
    root = make_repack(tmp_path)
    monkeypatch.setenv("FITUNPACK_UNARC", str(fake_unarc(tmp_path)))
    out = tmp_path / "out"
    assert main([str(root), "-o", str(out), "--external"]) == 0
    names = sorted(p.name for p in out.iterdir())
    assert names == ["fg-01.bin.out", "fg-02.bin.out", "fg-10.bin.out"]
    assert (
        main(
            [
                str(root),
                "-o",
                str(out),
                "--select",
                "fg-selective-*",
                "--external",
            ]
        )
        == 0
    )
    assert (out / "fg-selective-english.bin.out").exists()


def test_verify_only_and_skip_verify(tmp_path, monkeypatch):
    root = make_repack(tmp_path, corrupt=True)
    assert main([str(root), "--verify-only"]) == 1
    monkeypatch.setenv("FITUNPACK_UNARC", str(fake_unarc(tmp_path)))
    assert (
        main(
            [
                str(root),
                "-o",
                str(tmp_path / "o2"),
                "--skip-verify",
                "--external",
            ]
        )
        == 0
    )


def test_doctor_reports_tools(capsys):
    assert main(["--doctor"]) == 0
    out = capsys.readouterr().out
    assert "unarc / arc" in out and "srep" in out and "runs Windows" not in out


@pytest.mark.skipif(os.name == "nt", reason="Linux native-only execution policy")
def test_windows_extractor_rejected_even_with_wine(tmp_path, monkeypatch):
    from fitunpack import extract as ex

    monkeypatch.setattr(
        ex.shutil, "which", lambda n: "/usr/bin/wine" if n == "wine" else None
    )
    with pytest.raises(ex.ToolMissing, match="Wine fallback is disabled"):
        ex.build_command("/opt/unarc.exe", Path("/out"), Path("/r/fg-01.bin"))


@pytest.mark.skipif(os.name == "nt", reason="Linux native-only execution policy")
def test_renamed_pe_extractor_rejected(tmp_path, monkeypatch):
    from fitunpack import extract as ex

    monkeypatch.setattr(ex.shutil, "which", lambda n: None)
    tool = tmp_path / "unarc"
    tool.write_bytes(b"MZ-renamed-windows-executable")
    monkeypatch.setenv("FITUNPACK_UNARC", str(tool))
    assert ex.find_tool("FITUNPACK_UNARC", ["unarc"]) is None
    with pytest.raises(ex.ToolMissing, match="Wine fallback is disabled"):
        ex.build_command(str(tool), Path("/out"), Path("/r/a.bin"))


def test_codec_hint_names_missing_codec(monkeypatch):
    from fitunpack import extract as ex

    monkeypatch.setattr(ex.shutil, "which", lambda n: None)
    assert "srep" in ex.codec_hint("ERROR: can't run external compressor srep")
    assert ex.codec_hint("some unrelated failure") == ""


def test_tools_dir_added_to_path_for_extractor(tmp_path, monkeypatch):
    root = make_repack(tmp_path)
    marker = tmp_path / "env.txt"
    script = tmp_path / "envdump.py"
    script.write_text(
        "#!%s\nimport os,sys\nopen(%r,'w').write(os.environ['PATH'])\n"
        "dp=[a[3:] for a in sys.argv if a.startswith('-dp')][0]\n"
        % (sys.executable, str(marker))
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FITUNPACK_UNARC", str(script))
    assert (
        main(
            [
                str(root),
                "-o",
                str(tmp_path / "o"),
                "--tools-dir",
                "/my/codecs",
                "--external",
            ]
        )
        == 0
    )
    assert marker.read_text().startswith("/my/codecs")
