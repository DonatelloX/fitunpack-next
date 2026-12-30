"""Exclusive access to the resume directory, and file publication without copies."""

from contextlib import contextmanager
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile

from .arc import ArchiveError

WORK_NAME = ".fitunpack-native"
LOCK_NAME = "lock"
OWNER_NAME = "owner.json"
CLEANED_NAME = "cleanup.json"
# Temporary names created by this program. A live owner holds the lock, so a
# leftover found under the lock belongs to an interrupted run.
ARCHIVE_SCRATCH = ("farc-", "rzwb-", "stage-decoder-", "verified.partial")
# Decoded streams that duplicate the verified tree once it is complete.
DECODED_SCRATCH = (
    "block-", "input-block-", "solid.bin", "razor-transcript.bin", "decoder.log", OWNER_NAME,
)
WORK_SCRATCH = ("helper-stage-", "install-", "inner-pack-", "rtpatch-", "cls-stage-")
PUBLISH_SCRATCH = ".fitunpack-publish-"
LINK_UNSUPPORTED = {
    errno.EPERM, errno.EXDEV, errno.EMLINK, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS,
}


def work_folder(out, root=None):
    """Directory for resume data: inside the output, or private to it under ``root``."""
    if root is None:
        return out / WORK_NAME
    identity = hashlib.sha256(str(out.resolve()).encode()).hexdigest()[:12]
    return root / f"{out.name}-{identity}"


def check_work_root(root, out, source):
    """Reject a work root that would mix scratch with the output or the archives."""
    for folder, name in ((out, "output"), (source, "repack")):
        if root == folder or folder in root.parents:
            raise ArchiveError(f"--work-dir must be outside the {name} folder: {root}")


@contextmanager
def locked(work):
    """Hold the directory lock. Yield False if the filesystem has no flock."""
    if work.is_symlink():
        raise ArchiveError("native work directory must not be a symlink")
    with open(work / LOCK_NAME, "a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            exclusive = True
        except BlockingIOError:
            raise ArchiveError(f"another fitunpack process is using {work}") from None
        except OSError:
            exclusive = False
        yield exclusive


def read_json(path):
    """Return a JSON object, or an empty one when it is missing or damaged."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def claim(work, out):
    """Record which output a separate work folder belongs to, or refuse it."""
    owner = {"output": str(out.resolve())}
    path = work / OWNER_NAME
    if path.exists() and read_json(path) != owner:
        raise ArchiveError(f"{work} holds the resume data of another output; use another --work-dir")
    write_json(path, owner)


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def remove_scratch(folder, prefixes, log):
    for path in sorted(folder.iterdir()):
        if path.name.startswith(prefixes):
            log(f"  removing scratch from an interrupted run: {path.name}")
            remove(path)


def write_json(path, data):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data))
    os.replace(temporary, path)


def supports_links(folder, target=None):
    """Check whether files can share their data blocks between the two folders."""
    with NamedTemporaryFile(dir=folder, prefix=".fitunpack-link-") as probe:
        other = (target or folder) / (Path(probe.name).name + ".linked")
        try:
            os.link(probe.name, other)
            return os.path.samefile(probe.name, other)
        except OSError:
            return False
        finally:
            other.unlink(missing_ok=True)


def same_content(left, right):
    with left.open("rb") as a, right.open("rb") as b:
        while data := a.read(4 << 20):
            if data != b.read(len(data)):
                return False
        return not b.read(1)


def _confirm_existing(path, target):
    if target.is_symlink() or not target.is_file() or not same_content(path, target):
        raise ArchiveError(f"refusing to overwrite existing file: {target}")


def _write_back(stream):
    """Flush a staged copy and drop its cached pages, so that a check rereads it."""
    stream.flush()
    os.fsync(stream.fileno())
    try:
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        pass


def publish(path, target, intact=None):
    """Publish a complete file without replacing a competing writer.

    The verified tree and the output share data blocks when the filesystem
    has hard links. Otherwise, also between two filesystems, a copy is staged
    next to the target, read back and then renamed in. ``intact`` checks that
    copy against the archive CRC, which saves another read of the source;
    without it the copy is compared with the source.
    """
    try:
        os.link(path, target)
        return
    except FileExistsError:
        _confirm_existing(path, target)
        return
    except OSError as error:
        if error.errno not in LINK_UNSUPPORTED:
            raise
    with NamedTemporaryFile(dir=target.parent, prefix=PUBLISH_SCRATCH, delete=False) as output:
        staged = Path(output.name)
        try:
            with path.open("rb") as source:
                shutil.copyfileobj(source, output, 4 << 20)
            _write_back(output)
            output.close()
            if not (intact(staged) if intact else same_content(path, staged)):
                raise ArchiveError(f"the copy of {target.name} differs from its verified source")
            shutil.copymode(path, staged)
            try:
                # Exclusive creation reserves the name where links are missing.
                os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                _confirm_existing(path, target)
            else:
                try:
                    os.replace(staged, target)
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
        finally:
            staged.unlink(missing_ok=True)


def share(verified, target):
    """Replace a verified copy by a link to its identical published file."""
    temporary = verified.with_name(verified.name + ".fitunpack-link")
    try:
        temporary.unlink(missing_ok=True)
        os.link(target, temporary)
        os.replace(temporary, verified)
    except OSError:
        temporary.unlink(missing_ok=True)
