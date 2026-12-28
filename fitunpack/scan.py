"""Locate the parts of a FitGirl-style repack inside a folder."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

BIN_RE = re.compile(r"^fg-.*\.bin$", re.IGNORECASE)
SELECTIVE_RE = re.compile(r"^fg-(selective|optional)-.*\.bin$", re.IGNORECASE)


@dataclass
class Repack:
    root: Path
    setup: Path | None = None
    bins: list[Path] = field(default_factory=list)
    selective: list[Path] = field(default_factory=list)
    checksum_files: list[Path] = field(default_factory=list)

    @property
    def all_bins(self) -> list[Path]:
        return self.bins + self.selective

    def problems(self) -> list[str]:
        out = []
        if self.setup is None:
            out.append("no setup.exe found")
        if not self.bins and not self.selective:
            out.append("no fg-*.bin data files found")
        if not self.checksum_files:
            out.append("no checksum list found (verification not possible)")
        return out


def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def scan(folder: str | Path) -> Repack:
    root = Path(folder).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a directory")
    repack = Repack(root=root)

    for p in sorted(root.iterdir(), key=_natural_key):
        if not p.is_file():
            continue
        name = p.name.lower()
        if name == "setup.exe":
            repack.setup = p
        elif BIN_RE.match(p.name):
            (repack.selective if SELECTIVE_RE.match(p.name) else repack.bins).append(p)

    # Checksum lists: MD5/ folder (fitgirl-bins.md5) or any *.md5 / *.sfv next to setup.
    candidates = list(root.glob("*.md5")) + list(root.glob("*.sfv"))
    md5_dir = next((d for d in root.iterdir() if d.is_dir() and d.name.lower() == "md5"), None)
    if md5_dir:
        candidates += list(md5_dir.glob("*.md5")) + list(md5_dir.glob("*.sfv"))
    repack.checksum_files = sorted(set(candidates), key=_natural_key)
    return repack
