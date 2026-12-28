"""Standard FreeArc codecs: the original library and farc against stored streams."""

import hashlib
import os
from pathlib import Path
import subprocess

import pytest

from fitunpack import compatibility, freearc
from fitunpack.arc import ArchiveError
from fitunpack.cli import main
from fitunpack.status import Status
from . import freearc_fixtures as stored
from .freearc_fixtures.generate import is_stored, sources
from .test_farc import storing_control_archive

WORKER = os.environ.get("FITUNPACK_TEST_FREEARC")
FARC = os.environ.get("FITUNPACK_TEST_FARC")
# Optional emulator or wrapper, for example "qemu-aarch64" for an ARM64 build.
PREFIX = os.environ.get("FITUNPACK_TEST_FREEARC_PREFIX", "").split()
real_worker = pytest.mark.skipif(not WORKER, reason="requires a built fitunpack-freearc")
FIXTURES = stored.load()
NATIVE = [item for item in FIXTURES if freearc.handles(item["method"])]
IN_FARC = [
    item for item in FIXTURES
    if (freearc.inner_method(item["method"]) or item["method"].split(":")[0]) in freearc.FARC_METHODS
]


def name(item):
    return item["file"][:-4]


def stream(item):
    return (stored.DATA / item["file"]).read_bytes()


def run(tmp_path, method, data, size, *options):
    (tmp_path / "in").write_bytes(data)
    (tmp_path / "out").unlink(missing_ok=True)
    emulated = ("--no-sandbox", "1", "--memory-limit", "0") if PREFIX else ()
    return subprocess.run(
        [*PREFIX, WORKER, "decode", method, tmp_path / "in", tmp_path / "out",
         "--max-size", str(size), *emulated, *map(str, options)],
        capture_output=True, text=True, timeout=120,
    )


@pytest.fixture
def repack(tmp_path, monkeypatch):
    """Build a folder with one archive and an installer without helpers."""
    innoextract = tmp_path / "innoextract"
    innoextract.write_text("#!/bin/sh\nexit 0\n")
    innoextract.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(innoextract))

    def make(payload, expected, method):
        root = tmp_path / "repack"
        root.mkdir(exist_ok=True)
        (root / "setup.exe").write_bytes(b"synthetic")
        (root / "fg-01.bin").write_bytes(storing_control_archive(payload, expected, method.encode()))
        return [str(root), "--skip-verify", "-o", str(tmp_path / "result")]
    return make


def test_fixtures_are_intact_and_exercise_their_codec():
    plain = sources()
    for item in FIXTURES:
        data = plain[item["source"]]
        assert hashlib.sha256(data).hexdigest() == item["sha256"], item["file"]
        assert hashlib.sha256(stream(item)).hexdigest() == item["encoded_sha256"], item["file"]
        assert item["source"] == "random" or not is_stored(data, stream(item)), item["file"]
    covered = {item["method"].split(":")[0] for item in FIXTURES}
    assert covered == freearc.METHODS | freearc.FARC_METHODS | {"4x4"}


@real_worker
@pytest.mark.parametrize("item", NATIVE, ids=name)
def test_worker_rebuilds_the_original_bytes(tmp_path, item):
    data = stream(item)
    result = run(tmp_path, item["method"], b"HEAD" + data + b"TAIL", item["size"],
                 "--offset", 4, "--length", len(data))
    assert result.returncode == 0, result.stderr
    assert hashlib.sha256((tmp_path / "out").read_bytes()).hexdigest() == item["sha256"]


@pytest.mark.skipif(not FARC, reason="requires an installed farc")
@pytest.mark.parametrize("item", IN_FARC, ids=name)
def test_farc_rebuilds_the_original_bytes(tmp_path, monkeypatch, repack, item):
    monkeypatch.setenv("FITUNPACK_FARC", FARC)
    expected = sources()[item["source"]]
    assert main([*repack(stream(item), expected, item["method"]), "--farc"]) == 0
    assert (tmp_path / "result/fixture.out").read_bytes() == expected


@real_worker
@pytest.mark.skipif(bool(PREFIX), reason="the pipeline runs the worker directly")
@pytest.mark.parametrize("method", ["grzip", "lzp", "dict", "4x4:t2:b32kb:grzip", "storing+grzip"])
def test_native_pipeline_needs_an_explicit_choice(tmp_path, monkeypatch, capsys, repack, method):
    monkeypatch.setenv("FITUNPACK_FREEARC", WORKER)
    item = next(item for item in FIXTURES if item["method"] == method.removeprefix("storing+"))
    expected = sources()[item["source"]]
    arguments = repack(stream(item), expected, method)
    assert main(arguments) == 3
    assert Status.SYNTHETICALLY_VALIDATED in capsys.readouterr().err
    assert not (tmp_path / "result").exists()
    assert main([*arguments, "--native"]) == 0
    assert (tmp_path / "result/fixture.out").read_bytes() == expected


@real_worker
@pytest.mark.skipif(bool(PREFIX), reason="the pipeline runs the worker directly")
@pytest.mark.parametrize("method", ["grzip", "dict", "exe"])
def test_damaged_streams_never_reach_the_output(tmp_path, monkeypatch, repack, method):
    monkeypatch.setenv("FITUNPACK_FREEARC", WORKER)
    item = next(item for item in FIXTURES if item["method"] == method)
    data = bytearray(stream(item))
    data[len(data) // 2] ^= 0x55
    assert main([*repack(bytes(data), sources()[item["source"]], method), "--native"]) != 0
    assert not (tmp_path / "result/fixture.out").exists()


@real_worker
@pytest.mark.parametrize("item", [NATIVE[0], next(i for i in NATIVE if i["method"] == "grzip")], ids=name)
def test_worker_fails_cleanly(tmp_path, item):
    data, method = stream(item), item["method"]
    for broken in (data[:len(data) // 2], data[:7], b"\xff" * 64):
        result = run(tmp_path, method, broken, item["size"], "--idle-limit", 2)
        assert result.returncode == 1 and result.stderr.startswith("error: ")
        assert not (tmp_path / "out").exists()
    result = run(tmp_path, method, data, item["size"] - 1)
    assert result.returncode == 1 and "declared size" in result.stderr
    assert not (tmp_path / "out").exists()


@real_worker
def test_worker_refuses_programs_ciphers_and_unproven_codecs(tmp_path):
    for method in ("aes-256", "cls", "pmm", "ppmd", "lz4", "tta", "4x4:aes-256", "lzma;id", "", "4x4"):
        result = run(tmp_path, method, b"data", 10)
        assert result.returncode == 3 or method == "4x4", method
        assert not (tmp_path / "out").exists() or method == "4x4"
    (tmp_path / "kept").write_bytes(b"mine")
    result = subprocess.run(
        [*PREFIX, WORKER, "decode", "lzma", tmp_path / "in", tmp_path / "kept", "--max-size", "9"],
        capture_output=True,
    )
    assert result.returncode == 1 and (tmp_path / "kept").read_bytes() == b"mine"


@pytest.mark.parametrize("body, message", [
    ("exit 1", "unusable"), ("echo text", "unusable"), ("echo '[]'", "unusable"),
    ('echo \'{"worker":"fitunpack-freearc","api_version":9,"revision":"71f3ab3","methods":[]}\'', "expected API 1"),
])
def test_incompatible_worker_is_a_missing_dependency(tmp_path, monkeypatch, body, message):
    tool = tmp_path / "worker"
    tool.write_text(f"#!/bin/sh\n{body}\n")
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_FREEARC", str(tool))
    with pytest.raises(ArchiveError, match=message):
        freearc.connect()
    assert compatibility.native_assessment("grzip", {}, tmp_path, None).status == Status.MISSING_DEPENDENCY


def test_registry_states_per_backend(monkeypatch):
    monkeypatch.setattr(freearc, "connect", lambda: "/worker")

    def states(method):
        return (
            compatibility.farc_assessment(method, "/farc").status,
            compatibility.native_assessment(method, {}, Path("/none"), None).status,
        )

    proven, absent = Status.SYNTHETICALLY_VALIDATED, Status.DECODER_UNAVAILABLE
    assert states("lzma:1mb") == (proven, proven)
    assert states("ppmd:16:192mb") == (proven, absent)
    assert states("grzip:m1") == (absent, proven)
    assert states("4x4:b64kb:lzma") == (proven, proven)
    assert states("4x4:grzip") == (absent, proven)
    assert states("4x4:b128mb:rzw") == (Status.SUPPORTED, absent)
    assert states("4x4:aes-256") == (absent, absent)
    assert states("lz4")[0] == Status.UNKNOWN
