"""PFS0 core: format, planning, creation, resume, verification and progress."""

import ast
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import threading

import pytest

from pfs0tool import writer as creation
from pfs0tool.writer import create
from pfs0tool.errors import (
    Cancelled, FormatError, ManifestError, ResourceError, SourceError, StateError, UsageError,
    VerificationError,
)
from pfs0tool.layout import build_layout
from pfs0tool.lifecycle import Control, locked
from pfs0tool.manifest import parse_manifest
from pfs0tool.plan import plan_create
from pfs0tool.progress import Meter
from pfs0tool.reader import Container
from pfs0tool.resources import MIB, choose_buffer, parse_size
from pfs0tool.verification import verify

SMALL = 256 << 10


def raw(entries, table, data=b"", *, count=None, reserved=0):
    """Build a container by hand from (offset, size, name offset) rows."""
    head = struct.pack("<4sIII", b"PFS0", len(entries) if count is None else count, len(table), reserved)
    return head + b"".join(struct.pack("<QQII", *row, 0) for row in entries) + table + data


@pytest.fixture
def sources(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    for index, size in enumerate((700_000, 0, 1_500_001, 3)):
        (folder / f"f{index}.bin").write_bytes(bytes([65 + index]) * size)
    return folder


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out" / "c.pfs0"


def leftovers(out):
    return sorted(path.name for path in out.parent.iterdir())


def write_manifest(folder, **changes):
    files = [
        {"source": path.name, "name": path.name, "size": path.stat().st_size,
         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in sorted(folder.glob("*.bin"))
    ]
    files[0].update(changes)
    path = folder / "m.json"
    path.write_text(json.dumps({"schema_version": 1, "format": "pfs0", "files": files}))
    return path


class StopAfter:
    """Cancel once ``count`` bytes of a phase were processed."""

    def __init__(self, phase, count):
        self.phase, self.count, self.control, self.events = phase, count, Control(), []

    def __call__(self, event):
        self.events.append(event)
        if event["event"] == "progress" and event["phase"] == self.phase \
                and event["bytes_processed"] >= self.count:
            self.control.cancel()


def interrupted(sources, out, phase="writing", count=1_000_000):
    stop = StopAfter(phase, count)
    with pytest.raises(Cancelled):
        create(plan_create(out, input_dir=sources), control=stop.control, on_event=stop,
               buffer_size=SMALL, progress_interval=0)
    return stop


# Format


def test_layout_matches_the_published_format():
    layout = build_layout([("a", 3), ("bc", 2)])
    assert layout.metadata + b"xxxyy" == raw(
        [(0, 3, 0), (3, 2, 2)], b"a\0bc\0".ljust(32, b"\0"), b"xxxyy"
    )


def test_empty_container(tmp_path, out):
    (tmp_path / "none").mkdir()
    events = []
    create(plan_create(out, input_dir=tmp_path / "none"), on_event=events.append)
    assert out.read_bytes() == raw([], b"")
    assert [e for e in events if e["event"] == "progress"][-1]["overall_percent"] == 100


def test_offsets_above_4_gib():
    size = 5 << 30
    layout = build_layout([("a", size), ("b", size)])
    assert layout.offsets == (0, size)
    assert struct.unpack_from("<QQ", layout.metadata, 40) == (size, size)


@pytest.mark.parametrize("files", [
    [("a", 1), ("a", 1)], [("a", 1), ("A", 1)], [("../a", 1)], [("a/b", 1)], [("a\\b", 1)],
    [("..", 1)], [("", 1)], [("a\nb", 1)], [("\udcff", 1)], [("x" * 256, 1)],
    [("a", 1 << 63)], [("a", (1 << 63) - 2), ("b", 2)], [("a", (1 << 63) - 1)],
])
def test_layout_rejects(files):
    with pytest.raises(SourceError):
        build_layout(files)


def test_longest_name_survives_a_round_trip(tmp_path, out):
    path = tmp_path / ("é" * 127 + "x")
    path.write_bytes(b"data")
    create(plan_create(out, inputs=[path]))
    with Container(out) as container:
        assert container.entries[0].name == path.name


@pytest.mark.parametrize("data", [
    b"", b"PFS0", b"HFS0" + bytes(12),
    raw([], b"", count=1),
    raw([(0, 1, 0)], b"a\0"),                              # truncated payload
    raw([((1 << 64) - 1, 2, 0)], b"a\0", b"xx"),           # wraps in 64 bits
    raw([(0, 2, 0), (1, 1, 2)], b"a\0b\0", b"xx"),         # overlap
    raw([(0, 1, 9)], b"a\0", b"x"),                        # name offset
    raw([(0, 1, 0)], b"ab", b"x"),                         # unterminated
    raw([(0, 1, 0), (1, 1, 0)], b"a\0", b"xx"),            # duplicate
    raw([(0, 1, 0)], b"../a\0", b"x"), raw([(0, 1, 0)], b"\xff\0", b"x"),
    raw([(0, 1, 0)], b"\0", b"x"),
])
def test_reader_rejects(tmp_path, data):
    path = tmp_path / "bad"
    path.write_bytes(data)
    with pytest.raises(FormatError):
        Container(path)


def test_reader_limits_metadata_and_reports_oddities(tmp_path):
    path = tmp_path / "c"
    path.write_bytes(raw([(1, 1, 0)], b"a\0", b"-x--", reserved=7))
    with pytest.raises(FormatError):
        Container(path, max_metadata=16)
    with Container(path) as container:
        assert container.unreferenced_bytes == 3
        assert len(container.warnings) == 2


def test_reader_does_not_share_code_with_the_writer_and_core_is_independent():
    root = Path(creation.__file__).parent
    for path in root.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else \
                [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            assert not any(name.split(".")[0] == "fitunpack" for name in names), path
            if path.name == "reader.py":
                assert "layout" not in names


# Planning


def test_plan_order_filters_and_own_files(sources, tmp_path):
    (sources / "sub").mkdir()
    (sources / "sub" / "z.nca").write_bytes(b"z")
    (sources / "c.pfs0.part").write_bytes(b"old")
    output = sources / "c.pfs0"
    plan = plan_create(output, input_dir=sources)
    assert [f.container_name for f in plan.files] == ["f0.bin", "f1.bin", "f2.bin", "f3.bin"]
    assert plan.skipped == ["c.pfs0.part", "sub/"]
    plan = plan_create(output, input_dir=sources, recursive=True, include=["*.nca", "f0*"], exclude=["f*"])
    assert [f.container_name for f in plan.files] == ["z.nca"]
    plan = plan_create(output, inputs=[sources / "f3.bin", sources / "f0.bin"])
    assert [f.container_name for f in plan.files] == ["f3.bin", "f0.bin"]


def test_plan_rejects_unusable_sources(sources, out):
    for bad in (sources / "missing", sources):
        with pytest.raises(SourceError):
            plan_create(out, inputs=[bad])
    with pytest.raises(SourceError, match="companion"):
        plan_create(sources / "f0.bin", inputs=[sources / "f0.bin"])
    with pytest.raises(UsageError):
        plan_create(out, input_dir=sources, inputs=[sources / "f0.bin"])
    try:
        os.mkfifo(sources / "pipe")
    except OSError:
        pytest.skip("this file system has no named pipes")
    with pytest.raises(SourceError, match="regular"):
        plan_create(out, input_dir=sources)


def test_symlinks_need_an_explicit_policy(sources, out):
    (sources / "link.bin").symlink_to(sources / "f3.bin")
    with pytest.raises(SourceError, match="symbolic"):
        plan_create(out, input_dir=sources)
    plan = plan_create(out, input_dir=sources, symlinks="follow")
    assert plan.files[-1].container_name == "link.bin" and plan.files[-1].file_size == 3


@pytest.mark.parametrize("text", [
    "[]", "{", '{"schema_version": 2, "format": "pfs0", "files": []}',
    '{"schema_version": true, "format": "pfs0", "files": []}',
    '{"schema_version": 1, "format": "zip", "files": []}',
    '{"schema_version": 1, "format": "pfs0", "files": [{"source": "a", "sha-256": "x"}]}',
    '{"schema_version": 1, "format": "pfs0", "files": [{"source": "a", "sha256": "12"}]}',
    '{"schema_version": 1, "format": "pfs0", "files": [{"source": "a", "size": -1}]}',
    '{"schema_version": 1, "format": "pfs0", "files": [], "files": []}',
])
def test_manifest_rejects(text):
    with pytest.raises(ManifestError):
        parse_manifest(text.encode())


@pytest.mark.parametrize("source", ["../in/f0.bin", "/etc/hostname", "a\\b"])
def test_manifest_source_stays_below_its_base(sources, out, source):
    with pytest.raises(ManifestError):
        plan_create(out, manifest=write_manifest(sources, source=source))


def test_manifest_is_enforced(sources, out):
    result = create(plan_create(out, manifest=write_manifest(sources)))
    assert "SOURCE_MANIFEST_VERIFIED" in result.verified
    with pytest.raises(SourceError, match="size"):
        plan_create(out, manifest=write_manifest(sources, size=1))
    other = out.with_name("other")
    with pytest.raises(VerificationError):
        create(plan_create(other, manifest=write_manifest(sources, sha256="0" * 64)))
    assert not other.exists()


# Creation


def test_creation_is_byte_exact_reproducible_and_clean(sources, out):
    result = create(plan_create(out, input_dir=sources), write_sha256=True, write_manifest=True)
    data = out.read_bytes()
    assert data.endswith(b"".join(p.read_bytes() for p in sorted(sources.iterdir())))
    assert result.container_sha256 == hashlib.sha256(data).hexdigest()
    assert leftovers(out) == ["c.pfs0", "c.pfs0.manifest.json", "c.pfs0.sha256"]
    again = out.with_name("again")
    create(plan_create(again, input_dir=sources), buffer_size=SMALL)
    assert again.read_bytes() == data
    assert "SOURCE_MANIFEST_VERIFIED" not in result.verified
    report = verify(out, manifest=out.with_name("c.pfs0.manifest.json"))
    assert "PAYLOAD_INTEGRITY_VERIFIED" in report.verified
    assert verify(out).verified == ["STRUCTURAL_INTEGRITY_VERIFIED"]


def test_verification_detects_damage(sources, out):
    create(plan_create(out, input_dir=sources), write_manifest=True)
    manifest = out.with_name("c.pfs0.manifest.json")
    data = bytearray(out.read_bytes())
    data[-2] ^= 1
    out.write_bytes(data)
    with pytest.raises(VerificationError):
        verify(out, manifest=manifest)
    out.write_bytes(data[:-1])
    with pytest.raises(FormatError):
        verify(out)


def test_existing_output_needs_authorization(sources, out):
    out.parent.mkdir()
    out.write_bytes(b"precious")
    with pytest.raises(StateError):
        create(plan_create(out, input_dir=sources))
    assert out.read_bytes() == b"precious" and leftovers(out) == ["c.pfs0"]
    create(plan_create(out, input_dir=sources), overwrite=True)
    assert out.read_bytes()[:4] == b"PFS0"


@pytest.mark.parametrize("fallback", [False, True])
def test_publication_never_replaces_a_late_file(sources, out, monkeypatch, fallback):
    if fallback:  # As on DrvFS and exFAT.
        monkeypatch.setattr(creation.ctypes, "CDLL", lambda *a, **k: object())
    real = creation.publish_file

    def late(source, target, **options):
        Path(target).write_bytes(b"other process")
        real(source, target, **options)

    monkeypatch.setattr(creation, "publish_file", late)
    with pytest.raises(StateError):
        create(plan_create(out, input_dir=sources))
    assert out.read_bytes() == b"other process"


def test_rename_fallback_publishes(sources, out, monkeypatch):
    monkeypatch.setattr(creation.ctypes, "CDLL", lambda *a, **k: object())
    create(plan_create(out, input_dir=sources))
    assert leftovers(out) == ["c.pfs0"]


def test_space_limits(sources, out, monkeypatch):
    monkeypatch.setattr("pfs0tool.resources.free_space", lambda path: 1000)
    with pytest.raises(ResourceError, match="disk space"):
        create(plan_create(out, input_dir=sources))
    assert not out.parent.exists()


def test_fat32_file_limit_is_reported_before_writing(sources, out, monkeypatch):
    monkeypatch.setattr("pfs0tool.resources.filesystem_type", lambda path: "vfat")
    monkeypatch.setattr("pfs0tool.resources.FAT32_LIMIT", 1000)
    with pytest.raises(ResourceError, match="FAT32"):
        create(plan_create(out, input_dir=sources))


def test_disk_full_while_writing_can_be_resumed(sources, out, monkeypatch):
    real = creation._Creation._write_all

    def full(self, data):
        if self.index == 2:
            raise OSError(creation.errno.ENOSPC, "No space left on device")
        real(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(creation._Creation, "_write_all", full)
        with pytest.raises(ResourceError):
            create(plan_create(out, input_dir=sources))
    assert not out.exists()
    create(plan_create(out, input_dir=sources), resume=True)
    assert verify(out).verified


def test_source_changed_during_the_copy(sources, out):
    def touch(event):
        if event["event"] == "progress" and event["phase"] == "writing":
            os.utime(sources / "f2.bin", ns=(1, 1))

    with pytest.raises(SourceError, match="changed"):
        create(plan_create(out, input_dir=sources), on_event=touch)
    assert not out.exists()


def test_lock_excludes_a_second_writer(sources, out):
    plan = plan_create(out, input_dir=sources)
    out.parent.mkdir()
    with locked(plan.paths.lock):
        with pytest.raises(StateError, match="another process"):
            create(plan)
    create(plan)


# Interruption and resume


@pytest.mark.parametrize("phase", ["writing", "verifying"])
def test_cancel_then_resume(sources, out, phase):
    interrupted(sources, out, phase)
    assert leftovers(out) == ["c.pfs0.checkpoint.json", "c.pfs0.part"]
    with pytest.raises(StateError, match="partial"):
        create(plan_create(out, input_dir=sources))
    events = []
    result = create(plan_create(out, input_dir=sources), resume=True, on_event=events.append,
                    progress_interval=0)
    assert result.resumed_bytes >= 1_000_000
    clean = out.with_name("clean")
    create(plan_create(clean, input_dir=sources))
    assert out.read_bytes() == clean.read_bytes()
    assert_monotonic(events)


def test_resume_discards_unconfirmed_and_damaged_bytes(sources, out):
    interrupted(sources, out)
    part = out.with_name("c.pfs0.part")
    data = bytearray(part.read_bytes())
    data[200] ^= 1  # Inside the first payload.
    part.write_bytes(data + b"never confirmed")
    result = create(plan_create(out, input_dir=sources), resume=True)
    assert result.resumed_bytes == 0
    assert out.read_bytes().endswith(b"DDD") and verify(out).verified


def test_resume_refuses_changed_sources(sources, out):
    interrupted(sources, out)
    (sources / "f0.bin").write_bytes(b"new")
    with pytest.raises(StateError, match="changed"):
        create(plan_create(out, input_dir=sources), resume=True)
    create(plan_create(out, input_dir=sources), discard_partial=True)


def test_resume_after_a_kill_between_publication_and_cleanup(sources, out, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(creation._Creation, "finish", lambda self: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            create(plan_create(out, input_dir=sources))
    assert out.exists()
    create(plan_create(out, input_dir=sources), resume=True)
    assert leftovers(out) == ["c.pfs0"]


def test_hard_kill_and_resume(sources, out):
    (sources / "big.bin").write_bytes(os.urandom(8 * MIB))
    pid = os.fork()
    if pid == 0:
        def die(event):
            if event["event"] == "progress" and event["bytes_processed"] > 3 * MIB:
                os.kill(os.getpid(), 9)
        create(plan_create(out, input_dir=sources), on_event=die, progress_interval=0,
               checkpoint_interval=0, buffer_size=SMALL)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == -9
    assert not out.exists()
    result = create(plan_create(out, input_dir=sources), resume=True)
    assert result.resumed_bytes > 2 * MIB


def test_pause_stops_at_a_buffer_and_keeps_a_checkpoint(sources, out):
    control, events = Control(), []

    def on_event(event):
        events.append(event)
        if event["event"] == "progress" and event["bytes_processed"] >= 1_000_000 \
                and not any(e.get("state") == "PAUSED" for e in events):
            control.pause()
        if event.get("event") == "state" and event["state"] == "PAUSED":
            record = json.loads(out.with_name("c.pfs0.checkpoint.json").read_text())
            assert record["committed_output_bytes"] > 1_000_000
            threading.Timer(0.3, control.resume).start()

    create(plan_create(out, input_dir=sources), control=control, on_event=on_event,
           buffer_size=SMALL, progress_interval=0)
    states = [e["state"] for e in events if e["event"] == "state"]
    assert states[states.index("PAUSED") + 1] == "RESUMED" and states[-1] == "VERIFIED"
    paused = next(e for e in events if e["event"] == "progress" and e["paused"])
    assert paused["eta_seconds"] is None


# Progress and resources


def assert_monotonic(events):
    progress = [e for e in events if e["event"] == "progress"]
    overall = [e["overall_percent"] for e in progress]
    assert overall == sorted(overall) and overall[-1] == 100
    assert all(value < 100 for value in overall[:-1])
    for before, after in zip(progress, progress[1:]):
        if before["phase"] == after["phase"]:
            assert after["phase_percent"] >= before["phase_percent"]


def test_progress_is_monotonic_and_reaches_100_only_after_publication(sources, out):
    events = []

    def on_event(event):
        events.append(event)
        if event.get("overall_percent") == 100:
            assert out.exists()
        json.dumps(event)

    create(plan_create(out, input_dir=sources), on_event=on_event, buffer_size=SMALL,
           progress_interval=0)
    assert_monotonic(events)


def test_speed_eta_and_pause_use_active_time():
    now, events = [0.0], []
    meter = Meter("create", events.append, total=2000, interval=0, clock=lambda: now[0])
    meter.begin("writing", 1000)
    for _ in range(4):
        now[0] += 1
        meter.advance(100)
    assert events[-1]["speed_bytes_per_second"] == 100
    assert (events[-1]["eta_seconds"], events[-1]["overall_eta_seconds"]) == (6, 16)
    meter.pause()
    now[0] += 1000
    meter.unpause()
    now[0] += 1
    meter.advance(50)
    assert events[-1]["elapsed_seconds"] == 5
    assert events[-1]["speed_bytes_per_second"] == 50  # Recent speed only.
    assert events[-1]["average_speed_bytes_per_second"] == 90


def test_external_suspension_is_capped():
    now, events = [0.0], []
    meter = Meter("create", events.append, total=10, interval=0, max_gap=5, clock=lambda: now[0])
    meter.begin("writing", 10)
    now[0] += 3600
    meter.advance(1)
    assert events[-1]["elapsed_seconds"] == 5


def test_sizes_and_memory_budget():
    assert [parse_size(t) for t in ("1", "256KiB", "8M", "1 GB")] == [1, 256 << 10, 8 << 20, 1 << 30]
    with pytest.raises(UsageError):
        parse_size("1.5x")
    with pytest.raises(UsageError):
        choose_buffer(1)
    with pytest.raises(ResourceError):
        choose_buffer(memory_limit=1 << 20)
    assert choose_buffer(memory_limit=1 << 40) == 8 * MIB


@pytest.mark.skipif(not os.environ.get("PFS0_TEST_LARGE"), reason="writes 5 GiB; set PFS0_TEST_LARGE=1")
def test_payload_above_4_gib(tmp_path, out):
    path = tmp_path / "large.bin"
    with open(path, "wb") as stream:
        stream.truncate((4 << 30) + 12345)
        stream.seek(-4, 2)
        stream.write(b"tail")
    (tmp_path / "next.bin").write_bytes(b"after 4 GiB")
    create(plan_create(out, inputs=[path, tmp_path / "next.bin"]))
    with Container(out) as container:
        assert container.entries[1].offset > 1 << 32
        assert bytes(next(container.chunks(container.entries[1], bytearray(64)))) == b"after 4 GiB"


assert sys.version_info >= (3, 9)
