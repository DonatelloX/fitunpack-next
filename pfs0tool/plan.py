"""Source selection and the immutable plan of one container."""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import stat

from .errors import ManifestError, SourceError, UsageError
from .layout import Layout, build_layout
from .manifest import load_manifest

SYMLINK_POLICIES = ("reject", "follow")


@dataclass
class SourceFile:
    source_path: str
    container_name: str
    file_size: int
    source_mtime_ns: int
    source_inode: int
    source_device: int
    expected_hash: str | None = None
    computed_hash: str | None = None
    container_offset: int = 0  # Absolute position in the container.
    status: str = "PLANNED"

    def matches(self, info) -> bool:
        return (
            info.st_size == self.file_size
            and info.st_mtime_ns == self.source_mtime_ns
            and info.st_ino == self.source_inode
            and info.st_dev == self.source_device
        )

    def open(self):
        """Open the planned file and nothing that replaced it since."""
        try:
            stream = open(self.source_path, "rb", buffering=0)
        except FileNotFoundError:
            raise SourceError(f"source disappeared: {self.source_path}") from None
        try:
            self.check(os.fstat(stream.fileno()))
        except BaseException:
            stream.close()
            raise
        return stream

    def check(self, info=None):
        try:
            info = info or os.stat(self.source_path)
        except FileNotFoundError:
            raise SourceError(f"source disappeared: {self.source_path}") from None
        if not self.matches(info):
            raise SourceError(f"source changed while it was in use: {self.source_path}")


@dataclass(frozen=True)
class CompanionPaths:
    """Files this package creates next to a container."""

    output: Path
    part: Path
    checkpoint: Path
    lock: Path
    sha256: Path
    manifest: Path

    @classmethod
    def of(cls, output):
        # The parent is resolved, the last component is not: a link is never followed.
        output = Path(output)
        if output.name in ("", "..") or str(output).endswith(os.sep):
            raise UsageError(f"not a file path: {output}")
        output = output.parent.resolve() / output.name
        return cls(output, *(
            output.with_name(output.name + suffix)
            for suffix in (".part", ".checkpoint.json", ".lock", ".sha256", ".manifest.json")
        ))

    def all(self):
        return (
            self.output, self.part, self.checkpoint, self.checkpoint_temporary,
            self.lock, self.sha256, self.manifest,
        )

    @property
    def checkpoint_temporary(self):
        return self.checkpoint.with_name(self.checkpoint.name + ".tmp")


@dataclass
class Plan:
    paths: CompanionPaths
    files: list
    layout: Layout
    manifest_hash: str | None = None
    manifest_complete: bool = False
    skipped: list = field(default_factory=list)

    @property
    def plan_hash(self) -> str:
        # The device number is left out because it may change after a reboot.
        record = [hashlib.sha256(self.layout.metadata).hexdigest(), self.manifest_hash] + [
            [f.source_path, f.file_size, f.source_mtime_ns, f.source_inode, f.expected_hash]
            for f in self.files
        ]
        return hashlib.sha256(json.dumps(record).encode()).hexdigest()


def plan_create(
    output, *, input_dir=None, inputs=None, manifest=None, base_dir=None,
    include=(), exclude=(), recursive=False, symlinks="reject",
) -> Plan:
    """Select the sources and compute the exact layout without writing anything.

    Directory entries are sorted by the bytes of their names. Explicit inputs
    and manifests keep the order in which they are given.
    """
    if sum(source is not None for source in (input_dir, inputs, manifest)) != 1:
        raise UsageError("choose exactly one of input directory, input files and manifest")
    if (include or exclude or recursive) and input_dir is None:
        raise UsageError("include, exclude and recursive apply to an input directory")
    if base_dir is not None and manifest is None:
        raise UsageError("base directory applies to a manifest")
    if symlinks not in SYMLINK_POLICIES:
        raise UsageError(f"unknown symlink policy: {symlinks}")
    paths = CompanionPaths.of(output)
    skipped, manifest_hash, complete = [], None, False
    if input_dir is not None:
        chosen = _scan(Path(input_dir), include, exclude, recursive, symlinks, paths, skipped)
        files = [_source(path, Path(path).name, symlinks, paths) for path in chosen]
    elif inputs is not None:
        files = [_source(path, Path(path).name, symlinks, paths) for path in inputs]
    else:
        document = load_manifest(manifest)
        manifest_hash, complete = document.digest, document.complete
        base = Path(base_dir if base_dir is not None else Path(manifest).parent).resolve()
        files = [_manifest_source(base, item, symlinks, paths) for item in document.files]
    layout = build_layout((file.container_name, file.file_size) for file in files)
    for file, offset in zip(files, layout.offsets):
        file.container_offset = len(layout.metadata) + offset
    return Plan(paths, files, layout, manifest_hash, complete, skipped)


def _scan(root, include, exclude, recursive, symlinks, paths, skipped):
    if not root.is_dir():
        raise SourceError(f"not a directory: {root}")
    root = root.resolve()
    own = {str(path) for path in paths.all()}
    found, pending, visited = [], [root], {os.path.realpath(root)}
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                relative = Path(entry.path).relative_to(root).as_posix()
                if entry.path in own:
                    skipped.append(relative)
                    continue
                if entry.is_dir(follow_symlinks=symlinks == "follow"):
                    real = os.path.realpath(entry.path)
                    if recursive and real not in visited:
                        visited.add(real)
                        pending.append(Path(entry.path))
                    else:
                        skipped.append(relative + "/")
                    continue

                def matches(patterns):
                    return any(
                        fnmatchcase(entry.name, pattern) or fnmatchcase(relative, pattern)  # noqa: B023 - called at once
                        for pattern in patterns
                    )

                if (include and not matches(include)) or matches(exclude):
                    skipped.append(relative)
                else:
                    found.append(entry.path)
    skipped.sort()
    return sorted(found, key=lambda path: (os.fsencode(os.path.basename(path)), os.fsencode(path)))


def _manifest_source(base, item, symlinks, paths):
    parts = item.source.split("/")
    if item.source.startswith("/") or "\\" in item.source or ".." in parts:
        raise ManifestError(f"source must be a relative path without '..': {item.source!r}")
    path = base.joinpath(*parts)
    real = Path(os.path.realpath(path))
    if real != path and symlinks == "reject":
        raise SourceError(f"symbolic link in source path: {path}")
    if base != real and base not in real.parents:
        raise SourceError(f"source leaves the base directory: {item.source!r}")
    file = _source(path, item.name, symlinks, paths)
    if item.size is not None and item.size != file.file_size:
        raise SourceError(
            f"size of {path} is {file.file_size}, but the manifest records {item.size}"
        )
    file.expected_hash = item.sha256
    return file


def _source(path, name, symlinks, paths):
    path = Path(path)
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            if symlinks == "reject":
                raise SourceError(f"symbolic link: {path}")
            info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise SourceError(f"missing file: {path}") from None
    if not stat.S_ISREG(info.st_mode):
        raise SourceError(f"not a regular file: {path}")
    path = Path(os.path.realpath(path))
    for own in paths.all():
        if path == own or (own.exists() and os.path.samestat(info, own.stat())):
            raise SourceError(f"the output and its companion files cannot be an input: {path}")
    return SourceFile(
        str(path), name, info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev
    )
