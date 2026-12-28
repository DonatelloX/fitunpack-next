"""Remove intermediates once the installer manifest has been verified.

Selection is an allowlist. A file qualifies only if this program produced it:
resume data of the given archives, or an archive file that a supported
reconstruction consumed. Everything else stays and is reported.
"""

from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import stat

from .arc import ArchiveError
from .extract import output_layout
from .native import archive_identity, cleaned_archives
from .postprocess import reconstruction_inputs
from .space import GIB
from .workspace import (
    ARCHIVE_SCRATCH, CLEANED_NAME, DECODED_SCRATCH, LOCK_NAME, OWNER_NAME, WORK_NAME,
    WORK_SCRATCH, locked,
    work_folder, write_json,
)

YAZ0_CACHE = "odyssey-yaz0-v1"


@dataclass(frozen=True)
class Item:
    path: Path
    reason: str
    size: int
    identity: tuple  # Detects a replacement between planning and deletion.


@dataclass(frozen=True)
class Plan:
    out: Path
    items: tuple
    kept: tuple  # (path, reason)
    archives: tuple
    work: Path  # Equal to the record folder unless --work-dir is used.

    def root(self, path):
        return self.work if self.work in path.parents else self.out

    def name(self, path):
        return path.relative_to(self.out) if self.out in path.parents else path

    @property
    def reclaimable(self):
        """Bytes freed. A file with a surviving hard link frees nothing."""
        planned, files = {}, {}
        for item in self.items:
            device, inode, size, _, links = item.identity
            planned[device, inode] = planned.get((device, inode), 0) + 1
            files[device, inode] = size, links
        return sum(size for key, (size, links) in files.items() if planned[key] >= links)


def _identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def _symlinked(path, root):
    while path != root:
        if path.is_symlink():
            return True
        path = path.parent
    return False


def plan_cleanup(out, jobs, infos, setup_id, manifest, work_dir=None):
    """List removable files. The caller must have verified ``manifest`` already."""
    if not manifest:
        raise ArchiveError("cleanup requires a verified installer manifest")
    final = {name.lower() for name in manifest}
    items, kept = [], []
    sources = {_identity(job.archive.resolve())[:2] for job in jobs}

    def add(path, reason):
        inside = out in path.parents
        identity = None if _symlinked(path, out if inside else work) else _identity(path)
        if identity is None:
            kept.append((path, "not a regular file"))
        elif identity[:2] in sources:
            kept.append((path, "source archive"))
        elif inside and path.relative_to(out).as_posix().lower() in final:
            kept.append((path, "listed in the installer manifest"))
        else:
            items.append(Item(path, reason, identity[2], identity))

    def add_tree(folder, reason):
        for path in sorted(folder.rglob("*")):
            if path.is_symlink() or not path.is_dir():
                add(path, reason)

    inputs, folders = {}, {}
    for job in jobs:
        info = infos[job.archive]
        records = {
            entry.path: entry.size for block in info.blocks for entry in block.files
            if not entry.is_directory
        }
        consumed = reconstruction_inputs(setup_id, records)
        folders[archive_identity(job, setup_id)] = job, records, consumed, output_layout(setup_id, info)
        for name in consumed:
            inputs[out / job.subdir / name] = records[name]

    record, work = out / WORK_NAME, work_folder(out, work_dir)
    for folder in {record, work}:
        if folder.is_symlink():
            raise ArchiveError("native work directory must not be a symlink")
    for path in (
        path for folder in dict.fromkeys((record, work)) if folder.is_dir()
        for path in sorted(folder.iterdir())
    ):
        name = path.name
        if name in (LOCK_NAME, CLEANED_NAME, OWNER_NAME):
            continue
        if path.is_symlink() or not path.is_dir():
            kept.append((path, "not created by this version"))
        elif name in folders:
            job, records, consumed, layout = folders[name]
            redirected = {entry: out / target for entry, target in layout.items()}
            unpublished = _unpublished(
                path / "verified", out / job.subdir, records, consumed, redirected
            )
            if unpublished:
                kept.append((path, f"no published copy of {unpublished}"))
                continue
            for child in sorted(path.iterdir()):
                known = child.name in ("verified", "complete.json") or child.name.startswith(
                    ARCHIVE_SCRATCH + DECODED_SCRATCH
                )
                if not known:
                    kept.append((child, "not created by this version"))
                elif child.is_dir() and not child.is_symlink():
                    add_tree(child, "resume data")
                else:
                    add(child, "resume data")
        elif name == f"helpers-{setup_id[:16]}":
            add_tree(path, "installer helpers")
        elif name == YAZ0_CACHE:
            add_tree(path, "recompression cache")
        elif name.startswith(WORK_SCRATCH):
            add_tree(path, "interrupted scratch")
        else:
            kept.append((path, "belongs to an archive outside this selection"))

    for path, size in sorted(inputs.items()):
        if not path.is_file() and not path.is_symlink():
            continue
        if not path.is_symlink() and path.stat().st_size != size:
            kept.append((path, "size differs from the archive record"))
        else:
            add(path, "reconstruction input")
    return Plan(out, tuple(items), tuple(kept), tuple(folders), work)


def _unpublished(verified, destination, records, consumed, redirected):
    """Name a verified file whose published copy is missing or has another size."""
    for path in sorted(verified.rglob("*")) if verified.is_dir() else ():
        if path.is_dir() and not path.is_symlink():
            continue
        name = path.relative_to(verified).as_posix()
        if name in consumed:
            continue
        target = redirected.get(name, destination / name)
        if (
            name not in records or target.is_symlink() or not target.is_file()
            or target.stat().st_size != records[name]
        ):
            return name
    return None


def report_plan(plan, log, *, dry_run):
    totals = {}
    for item in plan.items:
        if dry_run:
            log(f"  removable {plan.name(item.path)} ({item.size} bytes, {item.reason})")
        count, size = totals.get(item.reason, (0, 0))
        totals[item.reason] = count + 1, size + item.size
    for path, reason in plan.kept:
        log(f"  kept {plan.name(path)}: {reason}")
    for reason, (count, size) in totals.items():
        log(f"  {reason}: {count} files, {size / GIB:.2f} GiB apparent size")
    log(
        f"{'CLEANUP_DRY_RUN' if dry_run else 'CLEANUP_PLANNED'} {len(plan.items)} files, "
        f"{plan.reclaimable} bytes recoverable ({plan.reclaimable / GIB:.2f} GiB)"
    )


def apply_plan(plan, log):
    """Delete the planned files and the directories they leave empty."""
    record = plan.out / WORK_NAME
    record.mkdir(mode=0o700, exist_ok=True)
    works = {record, plan.work}
    expected = plan.reclaimable
    with locked(record) as exclusive, ExitStack() as stack:
        if plan.work != record and plan.work.is_dir():
            exclusive = stack.enter_context(locked(plan.work)) and exclusive
        if not exclusive:
            raise ArchiveError("cleanup needs file locking, which this filesystem does not provide")
        # Written first: a later run then checks the final output before extracting.
        archives = sorted({*cleaned_archives(record), *plan.archives})
        write_json(record / CLEANED_NAME, {"archives": archives})
        # Completion records go first, so a partial deletion never looks complete.
        ordered = sorted(plan.items, key=lambda item: item.path.name != "complete.json")
        removed, changed = 0, 0
        parents = set()
        for item in ordered:
            current = None if _symlinked(item.path, plan.root(item.path)) else _current(item.path)
            # The link count drops while names of the same file are removed.
            if current is None or current[:4] != item.identity[:4]:
                log(f"  kept {plan.name(item.path)}: changed since planning")
                changed += 1
                continue
            item.path.unlink()
            removed += 1
            parents.update(
                parent for parent in item.path.parents
                if plan.root(item.path) in parent.parents and parent not in works
            )
        for parent in sorted(parents, key=lambda path: len(path.parts), reverse=True):
            _remove_empty(parent, recursive=not works.isdisjoint(parent.parents))
    recovered = "" if changed else f", {expected} bytes recovered ({expected / GIB:.2f} GiB)"
    log(f"CLEANUP_COMPLETED {removed} files removed{recovered}")


def _current(path):
    try:
        return _identity(path)
    except FileNotFoundError:
        return None


def _remove_empty(folder, *, recursive):
    """Remove an empty directory. Resume trees may also hold empty subdirectories."""
    for root, _, _ in os.walk(folder, topdown=False) if recursive else [(folder, (), ())]:
        try:
            os.rmdir(root)
        except OSError:
            pass
