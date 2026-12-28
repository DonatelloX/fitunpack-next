"""The fitunpack adapter around the PFS0 core."""

import sys

import pytest

from fitunpack.cli import main
from pfs0tool.reader import Container

from .test_farc import storing_control_archive

DATA = b"opaque payload"
DECODER = f"""#!{sys.executable}
import sys
from pathlib import Path
args = sys.argv[1:]
if "--help" in args:
    print("--no-postprocess"); raise SystemExit
target = Path(args[args.index("--output") + 1])
target.mkdir(parents=True, exist_ok=True)
(target / "fixture.out").write_bytes({DATA!r})
"""


@pytest.fixture
def repack(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    decoder = tmp_path / "farc"
    decoder.write_text(DECODER)
    decoder.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_FARC", str(decoder))
    root = tmp_path / "repack"
    root.mkdir()
    (root / "fg-01.bin").write_bytes(storing_control_archive(DATA, DATA, b"storing"))
    return root


def run(repack, out, *options):
    return main([str(repack), "--farc", "--skip-verify", "--no-progress", "-o", str(out), *options])


def test_export_after_extraction(repack, tmp_path, capsys):
    out = tmp_path / "game"
    options = ["--export-nsp", "--export-include", "fixture.*"]
    assert run(repack, out, *options) == 0
    with Container(out / "game.nsp") as container:
        assert [entry.name for entry in container.entries] == ["fixture.out"]
        assert bytes(next(container.chunks(container.entries[0], bytearray(99)))) == DATA
    assert "PFS0_EXPORT_VERIFIED" in capsys.readouterr().out
    assert run(repack, out, *options) == 3
    assert "destination exists" in capsys.readouterr().err
    assert run(repack, out, *options, "--export-overwrite") == 0


def test_export_never_guesses_between_directories(repack, tmp_path, capsys):
    out = tmp_path / "game"
    for name in ("one", "two"):
        (out / name).mkdir(parents=True)
        (out / name / f"{name}.nca").write_bytes(name.encode())
    assert run(repack, out, "--export-nsp") == 3
    assert "--export-source" in capsys.readouterr().err
    assert run(repack, out, "--export-nsp", "--export-source", "two") == 0
    assert run(repack, out, "--export-nsp", "--export-source", "..", "--export-overwrite") == 3


def test_export_without_matches_fails(repack, tmp_path, capsys):
    assert run(repack, tmp_path / "game", "--export-nsp") == 3
    assert "no file matches" in capsys.readouterr().err


@pytest.mark.parametrize("options", [
    ["--export-source", "x"], ["--export-nsp", "--list"],
    ["--export-nsp", "--export-manifest", "m", "--export-source", "x"],
])
def test_option_conflicts(repack, tmp_path, options):
    with pytest.raises(SystemExit):
        run(repack, tmp_path / "game", *options)
