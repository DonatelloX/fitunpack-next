import hashlib
from pathlib import Path

from fitunpack import compatibility, native
from fitunpack.cli import main
from .test_farc import storing_control_archive


def test_pinned_helper_check(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility.sys, "platform", "linux")
    monkeypatch.setattr(compatibility.platform, "machine", lambda: "x86_64")
    helper = tmp_path / "rz-1.03.7-stdio.exe"
    assert compatibility.assess("rzs", {}, tmp_path, None)[1].startswith("missing dependency")
    helper.write_bytes(b"synthetic component")
    assert compatibility.assess("rzs", {}, tmp_path, None)[1].startswith("unsupported decoder version")
    monkeypatch.setitem(native.PINS, "razor", hashlib.sha256(helper.read_bytes()).hexdigest())
    assert compatibility.assess("rzs", {}, tmp_path, None)[0]


def test_declared_codec_is_not_a_validated_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "find_tool", lambda *args: None)
    for method, aliases, detail in (
        ("xt2u", {}, "recognized, unsupported"),
        ("xt2u", {"xt2u": Path("tmp/xtool.exe")}, "unverified XTool profile"),
        ("new-codec", {}, "unrecognized"),
        ("srep:m3f:l256", {}, "missing dependency"),
    ):
        supported, message = compatibility.assess(method, aliases, tmp_path, None)
        assert not supported
        assert message.startswith(detail)


def test_cli_check_reports_blocker_without_an_output_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(compatibility, "find_tool", lambda *args: None)
    (tmp_path / "fg-01.bin").write_bytes(storing_control_archive(b"test", b"test", b"srep:m3yf+magic2"))
    output = tmp_path / "would-be-output"
    assert main([str(tmp_path), "--check-compatibility", "-o", str(output)]) == 3
    report = capsys.readouterr().out
    assert "missing dependency (setup.exe)" in report
    assert "Payload integrity is unverified" in report
    assert not output.exists()


def test_auto_routes_whole_archive_and_requires_helper_provider(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(compatibility, "assess", lambda *args: (True, "fixture"))
    profile = compatibility.MKW_ALIASES
    aliases = dict(profile)

    def metadata(method, paths=()):
        files = [SimpleNamespace(path=path, is_directory=False) for path in paths]
        return SimpleNamespace(
            blocks=[SimpleNamespace(method=method, packed_size=1, files=files)]
        )

    main_archive = (tmp_path / "fg-01.bin", metadata("+".join([*profile, "srep:m3yf", "magic2"])))
    provider = (
        tmp_path / "fg-03.bin",
        metadata("srep:m3yf+dispack070+delta+rzs", [
            item.as_posix()
            for exe in profile.values()
            for item in (exe, exe.with_name("libzstd.dll"))
        ]),
    )
    options = dict(
        farc="/bin/farc", aliases=aliases, helper_dir=tmp_path,
        helper_error=None, setup_id=compatibility.MKW_SETUP, mode="auto",
    )
    plans = list(compatibility.archive_plans([main_archive, provider], **options))
    assert [(archive.name, selected) for archive, selected, _ in plans] == [
        ("fg-03.bin", "farc"), ("fg-01.bin", "native"),
    ]
    assert [row[3].status for row in plans[1][2][-5:]] == ["SUPPORTED_WITH_PROFILE"] * 5
    ((_, selected, rows),) = compatibility.archive_plans([main_archive], **options)
    assert selected is None
    assert {row[3].status for row in rows[-5:]} == {"MISSING_DEPENDENCY"}


def test_farc_parallel_wrapper_eligibility_is_parameter_specific(tmp_path):
    from fitunpack.arc import inspect_archive

    archive = tmp_path / "fg-03.bin"
    for method, expected in ((b"4x4:b128mb:rzw", "farc"), (b"4x4:b128mb:unknown", None)):
        archive.write_bytes(storing_control_archive(b"test", b"test", method))
        info = inspect_archive(archive, file_records=True)
        ((_, backend, _),) = compatibility.archive_plans(
            [(archive, info)], farc="/bin/farc", aliases={}, helper_dir=tmp_path,
            helper_error=None, setup_id="", mode="auto",
        )
        assert backend == expected
