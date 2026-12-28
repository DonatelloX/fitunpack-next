"""Optional defaults from ~/.config/fitunpack/config.ini (command-line flags always win).

Example:
    [fitunpack]
    output_dir = ~/Games          ; games extract to <output_dir>/<Game Name>
    work_dir = ~/.cache/fitunpack ; resume data and scratch, e.g. on a native ext4 disk
    add_to_steam = false
    proton = proton_experimental
    steam_user = 12345678
    steam_dir = /home/me/.local/share/Steam
    threads = 8
"""
from __future__ import annotations

import configparser
import os
from pathlib import Path


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "fitunpack" / "config.ini"


def load_config(path: Path | None = None) -> dict:
    path = path or config_path()
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return {}
    if not cp.has_section("fitunpack"):
        return {}
    sec = cp["fitunpack"]
    cfg: dict = {}
    try:
        cfg["add_to_steam"] = sec.getboolean("add_to_steam", fallback=False)
    except ValueError:
        cfg["add_to_steam"] = False
    for key in ("proton", "steam_user", "steam_dir", "output_dir", "work_dir"):
        if sec.get(key):
            cfg[key] = sec.get(key).strip()
    if sec.get("threads", "").isdigit():
        cfg["threads"] = int(sec.get("threads"))
    return cfg
