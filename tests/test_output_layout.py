from fitunpack import cleanup, extract, safety

LM2HD_SETUP = "6f0906a659af528ef3fb4793ffe7a6a6d0f8d96f33c86c640927840affb507c8"
LM2HD_DIGEST = "919b35488f96654a93945808f680c7cbaf1e6b58ed003a95caf95309af5aaaae"
SONIC_SETUP = "9750b0297dc332b068e223a4deccdafed49bb6523ee607a05f71249d6fe4d0e8"
SONIC_DIGEST = "bbf01b39c261bf06d386de9aa42f8dc2d8d657b0abe65a903f07f5f71870b4fc"


def test_luigis_mansion_nsp_goes_to_manifest_path(monkeypatch):
    monkeypatch.setattr(safety, "metadata_digest", lambda _: LM2HD_DIGEST)
    assert extract.output_layout(LM2HD_SETUP, object()) == {"LM2HD.nsp": "data/games/LM2HD.nsp"}


def test_layout_is_empty_for_other_setup_or_archive(monkeypatch):
    monkeypatch.setattr(safety, "metadata_digest", lambda _: LM2HD_DIGEST)
    assert extract.output_layout(SONIC_SETUP, object()) == {}
    monkeypatch.setattr(safety, "metadata_digest", lambda _: "0" * 64)
    assert extract.output_layout(LM2HD_SETUP, object()) == {}


def test_sonic_layout_is_unchanged(monkeypatch):
    monkeypatch.setattr(safety, "metadata_digest", lambda _: SONIC_DIGEST)
    assert extract.output_layout(SONIC_SETUP, object()) == {
        "Sonic_Superstars.nsp": "data/games/Sonic_Superstars.nsp",
        "Sonic_Superstars_DLC.nsp": "DLC/Sonic_Superstars_DLC.nsp",
    }


def test_layout_returns_a_copy(monkeypatch):
    monkeypatch.setattr(safety, "metadata_digest", lambda _: LM2HD_DIGEST)
    extract.output_layout(LM2HD_SETUP, object())["x"] = "y"
    assert "x" not in extract.output_layout(LM2HD_SETUP, object())


def test_cleanup_finds_published_copy_at_installer_path(tmp_path):
    verified, out = tmp_path / "verified", tmp_path / "out"
    verified.mkdir()
    (verified / "LM2HD.nsp").write_bytes(b"game")
    (out / "data/games").mkdir(parents=True)
    (out / "data/games/LM2HD.nsp").write_bytes(b"game")
    records = {"LM2HD.nsp": 4}
    redirected = {"LM2HD.nsp": out / "data/games/LM2HD.nsp"}
    assert cleanup._unpublished(verified, out, records, (), redirected) is None
    assert cleanup._unpublished(verified, out, records, (), {}) == "LM2HD.nsp"
