import hashlib
import subprocess

import pytest

from fitunpack.arc import ArchiveError
from fitunpack import native


@pytest.mark.parametrize(
    ("packed", "size", "error"),
    [
        (b"\x00" * 4 + b"CM(\x05", 8, "frame length"),
        (b"\x08\x00\x00\x00CM(\x05", 7, "truncated"),
        (b"\x08\x00\x00\x00CM(", 8, "truncated"),
        (b"\x08\x00\x00\x00BAD!", 8, "signature"),
        (b"", (256 << 20) + 5, "size limits"),
    ],
)
def test_rzwb_rejects_bad_frame(tmp_path, packed, size, error):
    archive = tmp_path / "archive.bin"
    archive.write_bytes(b"before" + packed)
    with pytest.raises(ArchiveError, match=error):
        native.rzwb_span(archive, 6, size)


def test_rzwb_publishes_only_after_worker_success(tmp_path, monkeypatch):
    payload = b"CM(\x05synthetic"
    block_size = len(payload) + 4
    archive = tmp_path / "archive.bin"
    archive.write_bytes(b"before" + block_size.to_bytes(4, "little") + payload + b"after")
    helper = tmp_path / "helper.exe"
    helper.write_bytes(b"unrecognized")
    target = tmp_path / "stage.bin"
    with pytest.raises(ArchiveError, match="unsupported razor helper version"):
        native.decode_rzwb(archive, 6, block_size, target, helper, print)

    monkeypatch.setitem(native.PINS, "razor", hashlib.sha256(helper.read_bytes()).hexdigest())
    monkeypatch.setattr(native, "worker", lambda name, log: "razor")
    attempts = []

    def run(command, log, *, timeout):
        executable, image, frame, size, stage, mode = command
        assert executable == "razor"
        assert image.read_bytes() == helper.read_bytes()
        assert frame.read_bytes() == payload
        assert size == len(payload)
        assert mode == "--rzwb"
        assert timeout == 14400
        stage.write_bytes(b"result")
        attempts.append(stage)
        if len(attempts) == 1:
            raise subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(native, "run", run)
    with pytest.raises(ArchiveError, match="RZWB decompression failed"):
        native.decode_rzwb(archive, 6, block_size, target, helper, print)
    assert not target.exists()
    assert not list(tmp_path.glob("rzwb-*"))

    native.decode_rzwb(archive, 6, block_size, target, helper, print)
    assert target.read_bytes() == b"result"
    assert not list(tmp_path.glob("rzwb-*"))


def test_rzwb_helper_selection(tmp_path, monkeypatch):
    setup_helpers = tmp_path / "setup"
    setup_helpers.mkdir()
    data = tmp_path / "data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.delenv("FITUNPACK_RZWB_HELPER", raising=False)
    filename = "rz-1.03.7-stdio.exe"
    assert native.rzwb_helper(setup_helpers) == data / "fitunpack" / filename
    (setup_helpers / filename).touch()
    assert native.rzwb_helper(setup_helpers) == setup_helpers / filename
    custom = tmp_path / "custom.exe"
    monkeypatch.setenv("FITUNPACK_RZWB_HELPER", str(custom))
    assert native.rzwb_helper(setup_helpers) == custom
