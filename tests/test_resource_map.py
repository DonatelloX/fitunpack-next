import hashlib
import io
import struct

import pytest

from fitunpack.arc import ArchiveError
from fitunpack.cli import main
from fitunpack.resource_map import assemble_resources, read_literal_patch, read_resource_map


def test_resource_map_reassembles_gap_bytes_and_literal_patch(tmp_path):
    mapping = tmp_path / "fixture.nca.map"
    mapping.write_bytes(
        struct.pack("<I", 2)
        + b"temp\\late.szs\0" + struct.pack("<Q", 9)
        + b"temp\\early.szs\0" + struct.pack("<Q", 3)
    )
    patch = tmp_path / "fixture.x2"
    patch.write_bytes(struct.pack("<QQB", 15, 11, 1) + b"!")
    expected_size, corrections = read_literal_patch(patch)
    resources = []
    for item, data in zip(read_resource_map(mapping), [b"abc", b"xyz"]):
        source = tmp_path / item.path
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(data)
        resources.append((item.offset, source, len(data), 0))
    output = io.BytesIO()
    assemble_resources(output, io.BytesIO(b"000111222"), resources, expected_size, corrections)
    assert output.read() == b"000abc111xy!222"
    with pytest.raises(ArchiveError, match="truncated resource gap data"):
        assemble_resources(io.BytesIO(), io.BytesIO(b"00011"), resources, expected_size, corrections)


def test_resource_metadata_rejects_escape_truncation_and_overlap(tmp_path):
    path = tmp_path / "malformed"
    path.write_bytes(struct.pack("<I", 1) + b"temp\\..\\escape\0" + struct.pack("<Q", 0))
    with pytest.raises(ArchiveError, match="unsafe resource path"):
        read_resource_map(path)
    path.write_bytes(struct.pack("<QQB", 10, 8, 2) + b"x")
    with pytest.raises(ArchiveError, match="truncated x2 literal"):
        read_literal_patch(path)
    path.write_bytes(struct.pack("<QQB", 10, 8, 3) + b"xyz")
    with pytest.raises(ArchiveError, match="out-of-range"):
        read_literal_patch(path)


def test_final_manifest_distinguishes_missing_corrupt_and_extra(tmp_path, capsys):
    manifest = tmp_path / "fitgirl.md5"
    output = tmp_path / "out"
    output.mkdir()
    wanted = hashlib.md5(b"expected").hexdigest()
    manifest.write_text(f"{wanted} *valid.nca\n{wanted} *invalid.nca\n{wanted} *missing.nca\n")
    for name, payload in {
        "valid.nca": b"expected", "invalid.nca": b"altered",
        "fixture.nca.map": b"retained", "unlisted.txt": b"extra",
    }.items():
        (output / name).write_bytes(payload)
    args = [str(tmp_path), "--verify-final", "--final-manifest", str(manifest), "-o", str(output)]
    assert main(args) == 3
    report = capsys.readouterr().out
    assert "FINAL_OUTPUT_INCOMPLETE" in report
    assert "FINAL_OUTPUT_CORRUPTED" in report
    assert "intermediate fixture.nca.map" in report
    assert "extra unlisted.txt" in report
    assert (output / "fixture.nca.map").exists()
    (output / "invalid.nca").write_bytes(b"expected")
    (output / "missing.nca").write_bytes(b"expected")
    assert main(args) == 0
    assert "FINAL_OUTPUT_VERIFIED" in capsys.readouterr().out


def test_postprocess_only_reports_unsupported_without_decompressing(tmp_path, capsys, monkeypatch):
    from fitunpack import cli
    from .test_farc import storing_control_archive

    (tmp_path / "fg-01.bin").write_bytes(
        storing_control_archive(b"map", b"map", b"storing", filename=b"fixture.nca.map")
    )
    out = tmp_path / "out"
    out.mkdir()
    artifact = out / "fixture.nca.map"
    artifact.write_bytes(b"map")

    def unexpected(*args, **kwargs):
        pytest.fail("post-processing must not call extraction")

    monkeypatch.setattr(cli, "extract", unexpected)
    assert main([str(tmp_path), "--postprocess-only", "-o", str(out)]) == 3
    report = capsys.readouterr()
    assert "POSTPROCESS_REQUIRED" in report.out
    assert "POSTPROCESS_UNSUPPORTED" in report.err
    assert artifact.read_bytes() == b"map"


def test_rebuild_publishes_only_after_matching_final_md5(tmp_path, monkeypatch):
    from fitunpack import postprocess

    monkeypatch.setattr(postprocess, "ODYSSEY_STEM", "fixture")
    monkeypatch.setattr(postprocess, "ODYSSEY_RESULT", "final/fixture.nca")
    temporary = tmp_path / "temp"
    temporary.mkdir()
    (temporary / "resource.szs").write_bytes(b"resource")
    (tmp_path / "fixture.nca.map").write_bytes(
        struct.pack("<I", 2)
        + b"temp\\resource.szs\0" + struct.pack("<Q", 1)
        + b"temp\\resource.szs\0" + struct.pack("<Q", 10)
    )
    (tmp_path / "fixture.nca.sml").write_bytes(b"a-b")
    (tmp_path / "fixture.x2").write_bytes(struct.pack("<Q", 19))
    target = tmp_path / "final/fixture.nca"
    with pytest.raises(ArchiveError, match="does not match installer MD5"):
        postprocess.rebuild_odyssey(tmp_path, "0" * 32, lambda message: None)
    assert not target.exists()
    assert not list(target.parent.iterdir())
    expected = b"aresource-resourceb"
    postprocess.rebuild_odyssey(tmp_path, hashlib.md5(expected).hexdigest(), lambda message: None)
    assert target.read_bytes() == expected
    assert (temporary / "resource.szs").exists()


def test_odyssey_rebuild_recompresses_once_and_reuses_cached_resource(tmp_path, monkeypatch):
    from fitunpack import postprocess
    import shutil

    if not shutil.which("g++"):
        pytest.skip("native C++ worker")
    monkeypatch.setattr(postprocess, "ODYSSEY_STEM", "fixture")
    monkeypatch.setattr(postprocess, "ODYSSEY_RESULT", "final/fixture.nca")
    temporary = tmp_path / "temp"
    temporary.mkdir()
    (temporary / "resource.fgu").write_bytes(b"ABCABCABC")
    encoded = b"Yaz0" + struct.pack(">III", 9, 0, 0) + b"\xe0ABC\x40\x02"
    (tmp_path / "fixture.nca.map").write_bytes(
        struct.pack("<I", 1) + b"temp\\resource.szs\0" + struct.pack("<Q", 1)
    )
    (tmp_path / "fixture.nca.sml").write_bytes(b"[]")
    (tmp_path / "fixture.x2").write_bytes(
        struct.pack("<QQB", len(encoded) + 2, 11, 1) + b"\x80"
    )
    expected = b"[" + encoded[:10] + b"\x80" + encoded[11:] + b"]"
    digest = hashlib.md5(expected).hexdigest()
    postprocess.rebuild_odyssey(tmp_path, digest, lambda message: None)
    target = tmp_path / "final/fixture.nca"
    assert target.read_bytes() == expected
    target.unlink()

    def unexpected(*args, **kwargs):
        pytest.fail("the verified Yaz0 resource should be reused")

    monkeypatch.setattr(postprocess, "recompress", unexpected)
    postprocess.rebuild_odyssey(tmp_path, digest, lambda message: None)
    assert target.read_bytes() == expected
    assert (temporary / "resource.fgu").is_file()


def test_vcdiff_resource_recipe_routes_without_a_setup_digest(tmp_path):
    from fitunpack.postprocess import OPERATIONS, postprocess_plan
    from fitunpack.vcdiff_resources import RECIPE, read_recipe

    base = "a" * 32 + ".nca"
    result = "b" * 32 + ".nca"
    recipe = tmp_path / "recipe.txt"
    recipe.write_text(
        f'cmd /c ""fitgirl2-path\\work\\x.exe" -f -d -s '
        f'..\\{base}.sml ..\\{result}.sml.x ..\\{result}.sml&&del ..\\{result}.sml.x"\n'
        'cmd /c ""fitgirl2-path\\work\\fgpack.exe" --max-file-size=160 COMPRESS '
        '--compr 9 0001.fgu&&del 0001.fgu"\n',
        encoding="ascii",
    )
    plan = postprocess_plan("", [RECIPE, f"{base}.map", f"{base}.sml"])
    assert plan is OPERATIONS["vcdiff_resources"]
    parsed = read_recipe(recipe)
    assert (parsed.base, parsed.patch, parsed.result) == (base + ".sml", result + ".sml.x", result)
    assert parsed.levels == {"0001.fgu": 9}

    with recipe.open("a", encoding="ascii") as output:
        output.write("unexpected command\n")
    with pytest.raises(ArchiveError, match="unrecognized command"):
        read_recipe(recipe)


def test_x2n_vcdiff_publishes_only_after_installer_md5(tmp_path, monkeypatch):
    from fitunpack import postprocess
    from fitunpack.progress import Progress

    paths = ["game/res.goo", "res.fgpack", "res.goo.x2d.x", "res.goo.x2m"]
    base, pack, patch, index = [tmp_path / name for name in paths]
    base.parent.mkdir()
    base.write_bytes(b"abc")
    pack.write_bytes(b"base")
    patch.write_bytes(b"patch")
    index.write_bytes(struct.pack("<Q", 3) + b"\x01" + bytes(6) + b"\x01")
    assert postprocess.postprocess_plan("", paths) is postprocess.OPERATIONS["x2n_vcdiff"]

    def decode(command, **_kwargs):
        assert command[1:7] == ["-D", "-R", "-d", "-s", pack, patch]
        command[-1].write_bytes(b"Z")

    monkeypatch.setattr("fitunpack.process.run_active", decode)
    monkeypatch.setattr(postprocess, "find_tool", lambda *_args: "xdelta3")
    progress = Progress(enabled=False)
    with pytest.raises(ArchiveError, match="installer MD5"):
        postprocess.apply_x2n_vcdiff(tmp_path, paths[0], "0" * 32, print, progress=progress)
    assert base.read_bytes() == b"abc"
    postprocess.apply_x2n_vcdiff(
        tmp_path, paths[0], hashlib.md5(b"aZc").hexdigest(), print, progress=progress,
    )
    assert base.read_bytes() == b"aZc"
