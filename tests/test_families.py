"""Codec families, XTL0 payload scans and the worker decoder for unregistered aliases.

Set FITUNPACK_TEST_FARC and FITUNPACK_TEST_RECON to run the decoder cases. The
streams are synthetic; a passing alias says nothing about other aliases.
"""

import json
import os
from pathlib import Path
from struct import pack
import subprocess

import pytest

from fitunpack import compatibility, families, native
from fitunpack.arc import inspect_archive
from fitunpack.cli import main
from fitunpack.native import external_programs, external_xtools
from fitunpack.status import Status
from .test_farc import storing_control_archive
from .test_xtool_fixtures import CHUNKS, TERMINATOR, sample, system_lz4, xtl0, xtl0_lz4, xt_literals

FARC = os.environ.get("FITUNPACK_TEST_FARC")
RECON = os.environ.get("FITUNPACK_TEST_RECON")
real_farc = pytest.mark.skipif(not FARC, reason="requires an installed farc")
real_recon = pytest.mark.skipif(not RECON, reason="requires a built fitunpack-recon")

# The layout of a real arc.ini: several methods in one section, one exception.
ARC_INI = """
[External compressor:xt,xt4,xt8]
header = 0
unpackcmd = xtool.exe d:precomp:t100p - - <stdin> <stdout>

[External compressor:xt3p, xt3u,xt5new]
header = 0
unpackcmd = xtool.exe decode -t100p - - <stdin> <stdout>

[External compressor:xt3d9]
unpackcmd = "rtool.exe" decode -t100p - - <stdin> <stdout>

[External compressor:empty]
header = 0
"""


@pytest.fixture
def ini(tmp_path):
    path = tmp_path / "arc.ini"
    path.write_text(ARC_INI)
    return path


@pytest.fixture
def farc(monkeypatch):
    monkeypatch.setattr(families, "farc_codecs", lambda tool: frozenset({"xtool"}))
    return "/bin/farc"


def test_one_section_declares_several_methods(ini):
    assert external_xtools(ini) == dict.fromkeys(("xt3p", "xt3u", "xt5new"), Path("xtool.exe"))
    programs = external_programs(ini)
    assert programs["xt3u"] == programs["xt8"] == "xtool.exe"
    assert programs["xt3d9"] == "rtool.exe" and programs["empty"] == ""


@pytest.mark.parametrize("method, alias", [
    ("xtool", "KNOWN"), ("xtl", "KNOWN"), ("xt2", "KNOWN"), ("xt3png", "KNOWN"), ("XT3", "KNOWN"),
    ("xt2fgz", "PATTERN"), ("xt3u", "PATTERN"), ("xt3u:t4", "PATTERN"), ("xtool_zlib", "PATTERN"),
    ("xt4abc", "SIMILAR"), ("xt9", "SIMILAR"),
])
def test_names_select_a_candidate_only(farc, method, alias):
    candidate = families.resolve(method)
    assert (candidate.family.family_id, candidate.alias) == ("xtool", alias)
    result = compatibility.farc_assessment(method, farc)
    expected = Status.UNKNOWN_ALIAS if alias == "SIMILAR" else Status.KNOWN_FAMILY_UNVALIDATED
    assert result.status == expected and not result.ready


@pytest.mark.parametrize("method", ["nxt3", "lolxt3u", "new-codec", "x", "xt"])
def test_other_names_have_no_candidate(farc, method):
    assert families.resolve(method) is None
    if method != "xt":  # Registered on its own: another container.
        assert compatibility.farc_assessment(method, farc).status == Status.UNKNOWN


def test_arc_ini_confirms_or_contradicts_the_name(farc, ini):
    programs = external_programs(ini)
    assert families.resolve("xt3u", programs).declared
    assert families.resolve("xt5new", programs).declared
    result = compatibility.farc_assessment("xt3d9", farc, programs)
    assert result.status == Status.UNKNOWN_ALIAS and "rtool.exe" in result.detail
    # farc does not route this name, whatever program the installer uses.
    assert compatibility.farc_assessment("xt5new", farc, programs).status == Status.UNKNOWN_ALIAS


def test_backend_capabilities_are_asked(tmp_path):
    def build(name, text):
        tool = tmp_path / name
        tool.write_text(f"#!/bin/sh\n{text}\n")
        tool.chmod(0o755)
        return str(tool)

    def listing(available):
        data = {"codecs": [{"name": "xtool", "available": available}]}
        return f"echo '{json.dumps(data)}'"

    for tool, status in (
        (build("with", listing(True)), Status.KNOWN_FAMILY_UNVALIDATED),
        (build("without", listing(False)), Status.DECODER_UNAVAILABLE),
        (build("broken", "exit 1"), Status.DECODER_UNAVAILABLE),
        (None, Status.MISSING_DEPENDENCY),
    ):
        assert compatibility.farc_assessment("xt3u", tool).status == status


def scan(**changes):
    return {
        "format": "xtl0", "method": "zlib", "complete": True, "scanned_bytes": 1, "unsupported": [],
        "records": [], **changes,
    }


def record(name, decoder=True, evidence=Status.SYNTHETICALLY_VALIDATED, problem=None):
    return dict(name=name, decoder=decoder, evidence=evidence, problem=problem, reason="why", records=1)


@pytest.mark.parametrize("answer, status", [
    (scan(records=[record("zlib")]), Status.EXPERIMENTAL),
    (scan(records=[record("reflate", evidence=Status.FIXTURE_UNAVAILABLE)]), Status.EXPERIMENTAL),
    (scan(records=[record("zlib"), record("lzo", decoder=False, problem="SUBCODEC")]), Status.UNSUPPORTED_SUBCODEC),
    (scan(records=[record("zlib", decoder=False, problem="VERSION")]), Status.UNSUPPORTED_VERSION),
    (scan(unsupported=["outer compression 1"]), Status.UNSUPPORTED_SUBCODEC),
    (scan(format="unknown"), Status.UNKNOWN),
])
def test_no_scan_result_is_eligible_for_automatic_selection(answer, status):
    found = families.judge(answer)
    assert found.status == status and status not in compatibility.READY


def test_failed_reads_say_nothing_about_the_format(tmp_path, monkeypatch):
    from fitunpack.reconstruction import WorkerError

    for message, status in (
        ("missing dependency (fitunpack-recon)", Status.MISSING_DEPENDENCY),
        ("fitunpack-recon: xtl0: truncated stream", Status.FRAMING_UNSUPPORTED),
        ("fitunpack-recon: magic2: I/O error", Status.KNOWN_FAMILY_UNVALIDATED),
    ):
        def connect(message=message):
            raise WorkerError(message)

        monkeypatch.setattr(families, "connect", connect)
        assert families.probe(tmp_path, 0, 1, "").status == status


def repack(tmp_path, payload, expected, method):
    folder = tmp_path / "repack"
    folder.mkdir()
    (folder / "fg-01.bin").write_bytes(storing_control_archive(payload, expected, method))
    return folder


def test_blocked_report_separates_family_alias_and_payload(tmp_path, monkeypatch, capsys, farc):
    monkeypatch.setattr(compatibility, "find_farc", lambda **kwargs: farc)
    folder = repack(tmp_path, b"test", b"test", b"xt3u+srep:m3yf+magic2")
    assert main([str(folder), "--skip-verify", "-o", str(tmp_path / "out")]) == 3
    report = capsys.readouterr().err
    rows = [" ".join(line.split()) for line in report.splitlines()]
    for line in (
        "xt3u farc KNOWN_FAMILY_UNVALIDATED", "Candidate family: XTool", "Candidate format: XTL0",
        "Backend: farc", "Family support: AVAILABLE", "Alias validation: PENDING",
        "Payload support: NOT_VALIDATED", "Auto eligibility: NO",
    ):
        assert line in rows
    assert "--probe-payload" in report
    assert "fg-01.bin: stopped on purpose: no validated decoder for xt3u" in report
    assert "safety stop, not a malfunction" in report
    # The name alone is no reason to force a decoder.
    assert "--farc" not in report and "--native" not in report
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("program", "chain", "backend"), [
    ("xtool.exe", b"xt3u+srep:m3yf+magic2", "farc"),
    ("xtool.exe", b"xt3png+storing", "farc"),
    ("xtool.exe", b"xt2u+srep:m3yf+magic2", "farc"),
    ("rtool.exe", b"xt2u+srep:m3yf+magic2", None),
    ("", b"xt2u+srep:m3yf+magic2", None),
    ("xtool.exe", b"xt2u+unknown", None),
    ("rtool.exe", b"xt3u+srep:m3yf+magic2", None),
    ("", b"xt3u+srep:m3yf+magic2", None),
    ("xtool.exe", b"xt3u+unknown", None),
])
def test_auto_can_try_a_declared_xtool_decoder(tmp_path, farc, program, chain, backend):
    folder = repack(tmp_path, b"test", b"test", chain)
    archive = folder / "fg-01.bin"
    info = inspect_archive(archive, file_records=True)
    method = chain.split(b"+")[0].decode()
    _, selected, rows = next(compatibility.archive_plans(
        [(archive, info)], farc=farc, aliases={}, helper_dir=folder,
        helper_error=None, setup_id="", mode="auto", programs={method: program},
    ))
    assert selected == backend
    xtool = next(result for _, name, result, _ in rows if name == method)
    assert not xtool.ready
    if backend:
        assert xtool.status == Status.DECODER_VALIDATION_PENDING


def test_probe_needs_the_compatibility_check(tmp_path):
    with pytest.raises(SystemExit):
        main([str(tmp_path), "--probe-payload"])


# --- the real decoders ---

def run_scan(tmp_path, payload, *options, ok=True):
    path = tmp_path / "stream"
    path.write_bytes(payload)
    result = subprocess.run(
        [RECON, "xtool-scan", path, *map(str, options)], capture_output=True, text=True, timeout=60,
    )
    assert (result.returncode == 0) == ok, result.stderr
    assert "panicked" not in result.stderr
    return json.loads(result.stdout) if ok else result.stderr


def stream(method, records):
    """A one-chunk XTL0 stream of (flags, codec, option, data) records."""
    data = b"".join(item[3] for item in records)
    headers = b"".join(pack("<BiiiBI", flags, 1, len(body), -1, codec, option)
                       for flags, codec, option, body in records)
    return (
        b"XTL0" + pack("<iB", 1, len(method)) + method + pack("<iiBi", 0, -2, 0, 0)
        + pack("<iq", len(records), len(data)) + headers + data
        + bytes(4 * (len(records) + 1)) + pack("<i", 0) + TERMINATOR
    )


@real_recon
def test_scan_names_the_records(tmp_path):
    result = run_scan(tmp_path, xtl0(CHUNKS)[0])
    assert result["complete"] and result["decodable"] and result["validated"]
    assert [(item["name"], item["records"]) for item in result["records"]] == [("zlib", 3)]
    assert result["chunks"] == 3
    result = run_scan(tmp_path, stream(b"lz4hc", [(0, 7, 1 | 9 << 3, b"x" * 40)]))
    assert [item["name"] for item in result["records"]] == ["lz4hc"]


Z, OLD_Z = (6 * 10 + 8) << 3 | 7 << 10, (6 * 10 + 8) << 5 | 7 << 12
EXTENDED = b"plain" + b"meta" + pack("<I", 4)


@real_recon
@pytest.mark.parametrize("method, records, name, problem", [
    (b"lzo1x", [(0, 8, 0, b"d")], "lzo variant 0", "SUBCODEC"),
    (b"kraken", [(0, 10, 1, b"d")], "oodle variant 1", "SUBCODEC"),
    (b"zlib", [(0, 6, 5, b"d")], "zlib variant 5", "SUBCODEC"),
    (b"zstd", [(1, 10, 1 << 31, EXTENDED)], "zstd with corrections", "SUBCODEC"),
    # Codec 8 is LZO in XTool 0.7.9, but farc would recompress it as LZ4.
    (b"lz4+lzo1x", [(0, 7, 0, b"d"), (0, 8, 0, b"d")], "lzo variant 0", "SUBCODEC"),
    (b"zlib", [(0, 6, OLD_Z, b"d")], "zlib with old options", "VERSION"),
    (b"zlib", [(0, 3, 0, b"d")], "codec 3", "AMBIGUOUS"),
    (b"plugin", [(0, 6, Z, b"d")], "codec 6", "AMBIGUOUS"),
])
def test_scan_finds_records_without_a_decoder(tmp_path, method, records, name, problem):
    result = run_scan(tmp_path, stream(method, records))
    assert not result["decodable"]
    assert (name, problem) in [(item["name"], item["problem"]) for item in result["records"]]


@real_recon
def test_scan_reads_nested_streams(tmp_path):
    inner = pack("<iq", 1, 1) + pack("<BiiiBI", 0, 1, 1, -1, 6, 5) + b"d" + bytes(8) + TERMINATOR
    result = run_scan(tmp_path, stream(b"zlib", [(2, 6, Z, inner)]))
    assert {item["name"] for item in result["records"]} == {"zlib", "zlib variant 5"}


@real_recon
def test_scan_of_other_or_malformed_streams(tmp_path):
    for payload, name in ((b"nothing known here", "unknown"), (xt_literals(b"a"), "xt09")):
        result = run_scan(tmp_path, payload)
        assert result["format"] == name and not result["decodable"]
    data = xtl0(CHUNKS)[0]
    assert "data follows" in run_scan(tmp_path, data + b"x", ok=False)
    for cut in (9, 20, 60, len(data) // 2, len(data) - 1):
        assert "truncated" in run_scan(tmp_path, data[:cut], ok=False)
    wrong = bytearray(data)
    wrong[26] ^= 0xFF  # The chunk's declared size.
    run_scan(tmp_path, bytes(wrong), ok=False)
    partial = run_scan(tmp_path, data, "--max-size", 30_000)
    assert not partial["complete"] and partial["scanned_bytes"] == 30_000


@real_recon
def test_unknown_outer_stage_is_unsupported(tmp_path):
    assert "no decoder for nothing" in run_scan(tmp_path, b"data", "--outer", "nothing", ok=False)


@real_recon
@pytest.mark.parametrize("method, farc_takes_it", [(b"xt3u", True), (b"xt2fg", True), (b"xt2u", True), (b"xt9new", False)])
def test_xtool_aliases_use_the_declared_decoder(
    tmp_path, monkeypatch, capsys, method, farc_takes_it
):
    data = sample(130_000, 7)
    restored = system_lz4(data, 12)
    payload = xtl0_lz4(data, restored, 12, legacy=False, name=b"unity:lz4hc:l12")
    expected = b"gap" + restored + b"tail"
    monkeypatch.setenv("FITUNPACK_RECON", RECON)
    if FARC:
        monkeypatch.setenv("FITUNPACK_FARC", FARC)
    folder = repack(tmp_path, payload, expected, method + b"+storing")
    (folder / "setup.exe").write_bytes(b"synthetic")
    tool = tmp_path / "innoextract"
    tool.write_text(
        "#!/bin/sh\nwhile [ \"$1\" != --output-dir ]; do shift; done\nmkdir -p \"$2/tmp\"\n"
        f"printf '[External compressor:xt3,{method.decode()}]\\nunpackcmd = xtool.exe decode - -\\n'"
        " > \"$2/tmp/arc.ini\"\n"
    )
    tool.chmod(0o755)
    monkeypatch.setenv("FITUNPACK_INNOEXTRACT", str(tool))
    out = tmp_path / "out"
    auto_out = tmp_path / "auto"
    automatic = farc_takes_it and compatibility.find_farc(pinned=True) is not None
    expected_status = 0 if automatic else 3

    assert main([str(folder), "--skip-verify", "-o", str(auto_out)]) == expected_status
    if automatic:
        assert (auto_out / "fixture.out").read_bytes() == expected
    else:
        assert not auto_out.exists()
    capsys.readouterr()
    assert main([str(folder), "--check-compatibility", "--probe-payload", "-o", str(out)]) == expected_status
    report = capsys.readouterr().out
    assert "lz4hc x1" in report
    if automatic:
        assert "DECODER_VALIDATION_PENDING" in report
    else:
        assert "EXPERIMENTAL" in report and "CONFIRMED BY arc.ini" in report
        assert "--native" in report
        if FARC:
            assert ("--farc or --native" in report) == farc_takes_it

    assert main([str(folder), "--native", "--skip-verify", "-o", str(out)]) == 0
    assert (out / "fixture.out").read_bytes() == expected
    if FARC and farc_takes_it:
        assert main([str(folder), "--farc", "--skip-verify", "-o", str(tmp_path / "farc")]) == 0
        assert (tmp_path / "farc/fixture.out").read_bytes() == expected


@real_recon
def test_worker_refuses_records_before_writing(tmp_path, monkeypatch):
    from fitunpack.reconstruction import UnsupportedInput, Worker, WorkerError

    worker, target = Worker(RECON), tmp_path / "out"
    source = tmp_path / "in"
    source.write_bytes(stream(b"lzo1x", [(0, 8, 0, b"d")]))
    with pytest.raises(UnsupportedInput, match="lzo"):
        worker.decode("xtool-xtl0", source, target, maximum=1000)
    # A damaged LZ4 record: the size no longer matches.
    data = sample(9_000, 3)
    restored = system_lz4(data, 9)
    payload = xtl0_lz4(data[:-50] + bytes(50), restored, 9, legacy=False, name=b"lz4hc")
    source.write_bytes(payload)
    with pytest.raises(WorkerError):
        worker.decode("xtool-xtl0", source, target, maximum=1 << 20)
    # A nested stream that restores to nothing makes farc panic in a worker thread.
    source.write_bytes(stream(b"zlib", [(2, 6, Z, TERMINATOR)]))
    with pytest.raises(WorkerError, match="stopped on invalid data"):
        worker.decode("xtool-xtl0", source, target, maximum=1 << 20, timeout=60)
    assert not target.exists()


@real_farc
def test_pinned_farc_lists_the_decoder():
    assert families.XTOOL.backend_codec in families.farc_codecs(FARC)


def test_threads_limit_the_pools_that_hold_whole_chunks(tmp_path, monkeypatch):
    archive = tmp_path / "source.arc"
    archive.write_bytes(storing_control_archive(b"test", b"test", b"storing"))
    seen = []

    def run(command, **options):
        seen.append({key: value for key, value in options["env"].items() if key.startswith("FARC_")})
        if command[-1] != "--help":
            raise subprocess.CalledProcessError(3, command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(native.subprocess, "run", run)
    with pytest.raises(native.ArchiveError):
        native.extract_farc_archive(
            "/bin/farc", archive, tmp_path / "v", inspect_archive(archive, file_records=True), print, threads=2,
        )
    assert seen[-1] == {"FARC_LOLZ_THREADS": "2", "FARC_XTOOL_THREADS": "2"}
