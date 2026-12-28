from pathlib import Path

import pytest

from fitunpack import steam
from fitunpack.cli import main
from fitunpack.config import load_config


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(steam, "steam_running", lambda: False)


def make_steam(tmp_path: Path, with_config=True) -> Path:
    s = tmp_path / "Steam"
    (s / "userdata" / "12345" / "config").mkdir(parents=True)
    (s / "config").mkdir()
    if with_config:
        (s / "config" / "config.vdf").write_text(
            '"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
            '\t\t\t\t"CompatToolMapping"\n\t\t\t\t{\n\t\t\t\t\t"220"\n\t\t\t\t\t{\n'
            '\t\t\t\t\t\t"name"\t\t"proton_8"\n\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n'
        )
    return s


def make_game(tmp_path: Path) -> Path:
    g = tmp_path / "Cool Game v1.2.3 [FitGirl Repack]"
    (g / "bin").mkdir(parents=True)
    (g / "Game.exe").write_bytes(b"x" * 5000)
    (g / "bin" / "unins000.exe").write_bytes(b"x" * 90000)
    (g / "bin" / "vcredist_x64.exe").write_bytes(b"x" * 90000)
    (g / "Game.ico").write_bytes(b"ico")
    return g


def test_binary_vdf_roundtrip():
    d = {
        "shortcuts": {
            "0": {"appid": 2147483700, "AppName": "A", "IsHidden": 0, "tags": {}}
        }
    }
    raw = steam.dump_bin_vdf(d)
    assert raw.startswith(b"\x00shortcuts\x00") and raw.endswith(b"\x08\x08")
    assert steam.parse_bin_vdf(raw) == d


def test_text_vdf_roundtrip_with_escapes():
    t = {"A": {"b": 'x "q" \\ y', "C": {"d": "1"}}}
    assert steam.parse_text_vdf(steam.dump_text_vdf(t)) == t


def test_clean_name():
    assert steam.clean_name("Cool Game v1.2.3 [FitGirl Repack]") == "Cool Game"
    assert steam.clean_name("Some_Game (Build 1234) + 3 DLCs") == "Some Game"
    assert steam.clean_name("Hades-FitGirl Repack") == "Hades"


def test_pick_exe_skips_utilities(tmp_path):
    g = make_game(tmp_path)
    assert steam.pick_exe(g).name == "Game.exe"


def test_add_game_writes_shortcut(tmp_path):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    r = steam.add_game(g, steam_dir=str(s))
    assert r["action"] == "added" and r["name"] == "Cool Game"
    data = steam.parse_bin_vdf((s / "userdata/12345/config/shortcuts.vdf").read_bytes())
    e = data["shortcuts"]["0"]
    assert e["AppName"] == "Cool Game" and e["Exe"] == f'"{g / "Game.exe"}"'
    assert e["StartDir"] == f'"{g}"' and e["icon"] == str(g / "Game.ico")
    assert e["appid"] & 0x80000000


def test_add_game_twice_updates_instead_of_duplicating(tmp_path):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    steam.add_game(g, steam_dir=str(s))
    r = steam.add_game(g, steam_dir=str(s), icon=g / "Game.ico")
    assert r["action"] == "updated"
    data = steam.parse_bin_vdf((s / "userdata/12345/config/shortcuts.vdf").read_bytes())
    assert list(data["shortcuts"]) == ["0"]
    assert list((s / "userdata/12345/config").glob("shortcuts.vdf.fitunpack-*.bak"))


def test_existing_shortcuts_preserved(tmp_path):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    existing = {
        "shortcuts": {
            "0": {"appid": 1, "AppName": "Other", "Exe": '"/x"', "tags": {"0": "fav"}}
        }
    }
    (s / "userdata/12345/config/shortcuts.vdf").write_bytes(
        steam.dump_bin_vdf(existing)
    )
    steam.add_game(g, steam_dir=str(s))
    data = steam.parse_bin_vdf((s / "userdata/12345/config/shortcuts.vdf").read_bytes())
    assert data["shortcuts"]["0"]["AppName"] == "Other" and data["shortcuts"]["0"][
        "tags"
    ] == {"0": "fav"}
    assert data["shortcuts"]["1"]["AppName"] == "Cool Game"


def test_proton_mapping_added_and_others_kept(tmp_path):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    r = steam.add_game(g, steam_dir=str(s), proton="proton_experimental")
    cfg = steam.parse_text_vdf((s / "config/config.vdf").read_text())
    m = cfg["InstallConfigStore"]["Software"]["Valve"]["Steam"]["CompatToolMapping"]
    assert m["220"]["name"] == "proton_8"
    assert m[str(r["appid"])]["name"] == "proton_experimental"


def test_refuses_while_steam_running(tmp_path, monkeypatch):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    monkeypatch.setattr(steam, "steam_running", lambda: True)
    with pytest.raises(steam.SteamError, match="Steam is running"):
        steam.add_game(g, steam_dir=str(s))
    assert not (s / "userdata/12345/config/shortcuts.vdf").exists()


def test_malformed_shortcuts_not_overwritten(tmp_path):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    f = s / "userdata/12345/config/shortcuts.vdf"
    f.write_bytes(b"\x00shortcuts\x00\x07junk")
    with pytest.raises(steam.SteamError):
        steam.add_game(g, steam_dir=str(s))
    assert f.read_bytes() == b"\x00shortcuts\x00\x07junk"


def test_cli_steam_only_and_toggle(tmp_path, monkeypatch):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    assert (
        main([str(g), "--steam-only", "--steam-dir", str(s), "--name", "My Name"]) == 0
    )
    data = steam.parse_bin_vdf((s / "userdata/12345/config/shortcuts.vdf").read_bytes())
    assert data["shortcuts"]["0"]["AppName"] == "My Name"


def test_cli_steam_failure_does_not_lose_extraction(tmp_path, monkeypatch):
    s, g = make_steam(tmp_path), make_game(tmp_path)
    monkeypatch.setattr(steam, "steam_running", lambda: True)
    assert main([str(g), "--steam-only", "--steam-dir", str(s)]) == 4


def test_config_file_enables_steam_and_flag_overrides(tmp_path, monkeypatch):
    from tests.test_fitunpack import make_repack, fake_unarc

    cfgdir = tmp_path / "xdg" / "fitunpack"
    cfgdir.mkdir(parents=True)
    s = make_steam(tmp_path)
    (cfgdir / "config.ini").write_text(
        f"[fitunpack]\nadd_to_steam = true\nsteam_dir = {s}\n"
    )
    assert load_config()["add_to_steam"] is True
    root = make_repack(tmp_path)
    monkeypatch.setenv("FITUNPACK_UNARC", str(fake_unarc(tmp_path)))
    out = tmp_path / "out"
    # --no-add-to-steam beats the config file
    assert main([str(root), "-o", str(out), "--no-add-to-steam", "--external"]) == 0
    assert not (s / "userdata/12345/config/shortcuts.vdf").exists()
    # config enables it, but the fake extractor makes no exe, so Steam step reports failure (exit 4)
    assert main([str(root), "-o", str(tmp_path / "out2"), "--external"]) == 4


def test_default_output_is_games_dir_with_clean_name(tmp_path):
    from fitunpack.cli import build_parser, default_output

    root = tmp_path / "Cool Game v1.2.3 [FitGirl Repack]"
    assert default_output(root, build_parser().parse_args([str(root)]), {}) == Path(
        "/mnt/d/Games/Cool Game"
    )


def test_output_dir_from_config_and_dash_o_wins(tmp_path, monkeypatch):
    from tests.test_fitunpack import make_repack, fake_unarc

    cfgdir = tmp_path / "xdg" / "fitunpack"
    cfgdir.mkdir(parents=True)
    (cfgdir / "config.ini").write_text(
        f"[fitunpack]\noutput_dir = {tmp_path / 'lib'}\n"
    )
    root = make_repack(tmp_path)
    monkeypatch.setenv("FITUNPACK_UNARC", str(fake_unarc(tmp_path)))
    assert main([str(root), "--external"]) == 0
    assert (tmp_path / "lib" / "repack" / "fg-01.bin.out").exists()
    assert main([str(root), "-o", str(tmp_path / "explicit"), "--external"]) == 0
    assert (tmp_path / "explicit" / "fg-01.bin.out").exists()


def test_numeric_records_inf_falls_back_instead_of_crashing(
    tmp_path, monkeypatch, capsys
):
    from tests.test_fitunpack import make_repack

    root = make_repack(tmp_path)
    fake = tmp_path / "fake_innoextract.py"
    import sys
    import stat

    fake.write_text(
        "#!%s\nimport sys, pathlib\nd = sys.argv[sys.argv.index('-d') + 1]\n"
        "pathlib.Path(d, 'tmp').mkdir(parents=True, exist_ok=True)\n"
        "pathlib.Path(d, 'tmp', 'records.inf').write_text('4915 3516 0 0\\n')\n"
        % sys.executable
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(fake))
    assert main([str(root), "--list"]) == 0
    out = capsys.readouterr().out
    assert "fallback" in out and "fg-01.bin" in out
