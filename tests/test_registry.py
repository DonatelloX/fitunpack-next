"""Variant reports and the registration of authorized stage decoders."""

import pytest

from fitunpack import backends, compatibility
from fitunpack.backends import StageBackend
from fitunpack.cli import main
from fitunpack.status import KEYED, Status, Transformation, names
from fitunpack.variants import VARIANTS, report
from .test_farc import storing_control_archive

KEY = 0x5A


def decode(source, offset, length, target):
    with source.open("rb") as stream:
        stream.seek(offset)
        target.write_bytes(bytes(byte ^ KEY for byte in stream.read(length)))


def synthetic(**changes):
    """A made-up keyed transformation with its own public key. Unrelated to any format."""
    return StageBackend(**{
        "backend_id": "synthetic-xor", "method": "synthkeyed", "format_version": "1",
        "transformation": Transformation.CRYPTOGRAPHIC, "license": "MIT",
        "validation_status": Status.SYNTHETICALLY_VALIDATED, "decode": decode,
        "authorization": "written for this test", **changes,
    })


@pytest.fixture(autouse=True)
def clean_registry():
    yield
    for method in ("synthkeyed", "ktsr"):
        backends.unregister(method)


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: None)
    tool = tmp_path / "innoextract"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    root = tmp_path / "repack"
    root.mkdir()
    (root / "setup.exe").write_bytes(b"synthetic")
    (root / "fg-01.bin").write_bytes(storing_control_archive(
        bytes(byte ^ KEY for byte in b"plain"), b"plain", b"synthkeyed+storing"))
    return root


def test_registered_decoder_joins_the_pipeline_without_other_changes(source, tmp_path, capsys):
    args = [str(source), "--skip-verify", "-o", str(tmp_path / "out")]
    assert main(args) == 3
    assert "UNKNOWN" in capsys.readouterr().err
    backends.register(synthetic())
    assert main(args) == 0
    assert (tmp_path / "out/fixture.out").read_bytes() == b"plain"


@pytest.mark.parametrize("changes, reason", [
    ({"validation_status": Status.FIXTURE_UNAVAILABLE}, "FIXTURE_UNAVAILABLE"),
    ({"missing": lambda: "missing dependency (tool)"}, "MISSING_DEPENDENCY"),
])
def test_unproven_or_incomplete_decoders_are_not_selected(source, tmp_path, capsys, changes, reason):
    backends.register(synthetic(**changes))
    assert main([str(source), "--skip-verify", "-o", str(tmp_path / "out")]) == 3
    assert reason in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("changes, message", [
    ({"license": ""}, "license is required"), ({"authorization": ""}, "requires an authorization"),
    ({"method": "srep:m3yf"}, "already has a decoder"),
    ({"method": "ktsr", "transformation": Transformation.COMPRESSION}, "registered as CRYPTOGRAPHIC"),
    ({"transformation": Transformation.PROTECTED}, "out of scope"),
    ({"transformation": "other"}, "unknown transformation"), ({"validation_status": "FINE"}, "unknown"),
])
def test_registration_rules(changes, message):
    with pytest.raises(ValueError, match=message):
        backends.register(synthetic(**changes))


def test_variants_are_consistent():
    for variant in VARIANTS:
        assert variant.status in names(Status) and variant.transformation in names(Transformation)
        assert set(variant.methods) <= set(compatibility.CODECS)
        for method in variant.methods:
            assert compatibility.CODECS[method].transformation == variant.transformation
        if variant.automatic:
            assert all(state == "PASS" for _, state in variant.parts)
    assert compatibility.CODECS["ktsr"].transformation == Transformation.CRYPTOGRAPHIC
    assert Transformation.PROTECTED in KEYED
    assert not any(codec.transformation == Transformation.PROTECTED for codec in compatibility.CODECS.values())


def test_framing_does_not_count_as_codec_support(capsys):
    (legacy,) = (variant for variant in VARIANTS if variant.variant_id == "xt09")
    lines = [line.split() for line in report(legacy)]
    for row in (["Framing", "parser:", "PASS"], ["Codec", "0", "decoder:", "MISSING"],
                ["Bit-exact", "validation:", "INCOMPLETE"], ["Automatic", "backend", "eligibility:", "NO"]):
        assert row in lines
    assert compatibility.CODECS["xt"].validation_level == Status.PARTIALLY_IMPLEMENTED
    assert main(["--codec-report"]) == 0
    text = capsys.readouterr().out
    assert "CODEC COMPATIBILITY REPORT" in text and "Backend: preflate-rs" in text


def test_report_of_a_folder_lists_only_its_methods(source, capsys):
    assert main([str(source), "--codec-report"]) == 0
    text = capsys.readouterr().out
    assert "Method: synthkeyed" in text and "UNKNOWN_TRANSFORMATION" in text
    assert "KTSR" not in text
    assert main([str(source.parent / "none"), "--codec-report"]) == 2


@pytest.mark.parametrize("declared, key, expected", [
    ("example.exe", 0x5A, 0), ("other.exe", 0x5A, 3), ("example.exe", 0x5B, 3),
])
def test_local_linux_stage_decoder_checks_declaration_and_crc(source, tmp_path, declared, key, expected):
    import hashlib
    import json

    inno = tmp_path / "innoextract"
    inno.write_text(f"""#!/bin/sh
while [ "$1" != "--output-dir" ]; do
    [ "$#" -gt 0 ] || exit 0
    shift
done
mkdir -p "$2/tmp"
printf '[External compressor:synthkeyed]\nheader = 0\nunpackcmd = {declared} <stdin> <stdout>\n' > "$2/tmp/arc.ini"
""")
    program = tmp_path / "decoder"
    program.write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        f"sys.stdout.buffer.write(bytes(byte ^ {key} for byte in sys.stdin.buffer.read()))\n"
    )
    manifest = tmp_path / "decoders.json"
    manifest.write_text(json.dumps({"decoders": {"synthkeyed": {
        "program": "example.exe",
        "executable": str(program),
        "sha256": hashlib.sha256(program.read_bytes()).hexdigest(),
        "license": "MIT",
        "transformation": Transformation.CRYPTOGRAPHIC,
        "authorization": "written for this test",
    }}}))
    out = tmp_path / "out"
    assert main([str(source), "--skip-verify", "--stage-decoders", str(manifest), "-o", str(out)]) == expected
    assert (out / "fixture.out").is_file() == (expected == 0)
    if expected == 0:
        assert (out / "fixture.out").read_bytes() == b"plain"
    assert backends.find("synthkeyed") is None
