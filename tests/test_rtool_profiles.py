from fitunpack import rtool


def test_each_profile_matches_only_its_own_archive(monkeypatch):
    for setup_id, digest in rtool.PROFILES.items():
        monkeypatch.setattr(rtool, "metadata_digest", lambda _, digest=digest: digest)
        assert rtool.matches(setup_id, object())
        others = [other for other in rtool.PROFILES if other != setup_id]
        assert not any(rtool.matches(other, object()) for other in others)
    assert not rtool.matches("0" * 64, object())
    assert rtool.LEGO_HORIZON_SETUP in rtool.PROFILES
