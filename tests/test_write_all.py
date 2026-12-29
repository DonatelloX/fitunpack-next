import errno

import pytest

from fitunpack.arc import write_all


class _Short:
    """A file that refuses large writes, as a fragmented WSL2 kernel does."""

    def __init__(self, error=errno.ENOMEM, limit=16 * 1024):
        self.data, self.error, self.limit = bytearray(), error, limit

    def write(self, chunk):
        if len(chunk) > self.limit:
            raise OSError(self.error, "refused")
        self.data += chunk
        return len(chunk)


def test_large_write_is_retried_in_small_pieces():
    output, data = _Short(), bytes(range(256)) * 400
    write_all(output, data)
    assert output.data == data


def test_other_errors_and_lasting_shortage_are_reported(monkeypatch):
    with pytest.raises(OSError, match="refused"):
        write_all(_Short(errno.ENOSPC), bytes(100_000))
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(OSError, match="refused"):
        write_all(_Short(limit=0), bytes(100_000))
