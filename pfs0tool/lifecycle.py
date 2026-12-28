"""Pause, cancellation, locking and durable checkpoints."""

from __future__ import annotations

from contextlib import contextmanager
import errno
import json
import os
import time

from .errors import Cancelled, StateError

try:
    import fcntl
except ImportError:  # Native Windows: reading works, writing has no lock.
    fcntl = None

PAUSE_POLL_SECONDS = 0.1


class Control:
    """Requests from another thread or a signal handler.

    Plain attributes are used on purpose: a signal handler may interrupt the
    main thread inside a lock, which a condition variable would deadlock on.
    """

    def __init__(self):
        self.paused = False
        self.cancelled = False

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def toggle(self):
        self.paused = not self.paused

    def cancel(self):
        self.cancelled = True

    def boundary(self, meter, save=None):
        """Honour a request between two buffers. ``save`` stores a checkpoint."""
        if self.paused and not self.cancelled:
            if save:
                save()
            state = meter.state
            meter.pause()
            meter.set_state("PAUSED")
            while self.paused and not self.cancelled:
                time.sleep(PAUSE_POLL_SECONDS)
            meter.unpause()
            if not self.cancelled:
                meter.set_state("RESUMED")
                meter.state = state
        if self.cancelled:
            if save:
                save()
            raise Cancelled("cancelled")


@contextmanager
def locked(path):
    """Hold an exclusive lock file and remove it afterwards."""
    if fcntl is None:
        raise StateError("writing needs POSIX file locks, which this platform lacks")
    while True:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o666)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            os.close(descriptor)
            if error.errno in (errno.EAGAIN, errno.EACCES):
                raise StateError(f"another process is using this output: {path}") from None
            raise
        try:
            # The previous owner may have removed the file before we locked it.
            current = os.path.samestat(os.fstat(descriptor), os.stat(path))
        except FileNotFoundError:
            current = False
        if current:
            break
        os.close(descriptor)
    try:
        yield
    finally:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        os.close(descriptor)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    except OSError as error:
        # Some file systems have no directory sync.
        if error.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            raise
    finally:
        os.close(descriptor)


def write_durably(path, data, *, temporary):
    """Replace ``path`` so that a crash leaves either the old or the new file."""
    with open(temporary, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    sync_directory(os.path.dirname(path))


def load_checkpoint(path):
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise StateError(f"unreadable checkpoint {path}: {error}") from None
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise StateError(f"unsupported checkpoint: {path}")
    return data
