"""Add an extracted game to Steam as a non-Steam shortcut (native Steam on Linux).

Writes userdata/<id>/config/shortcuts.vdf (binary VDF) and, optionally, a Proton
compatibility-tool mapping in config/config.vdf (text VDF). Steam must be closed
while this runs, because Steam rewrites both files on exit.
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path


class SteamError(RuntimeError):
    pass


# ---------------------------------------------------------------- binary VDF
def parse_bin_vdf(data: bytes) -> dict:
    pos = 0

    def cstr() -> str:
        nonlocal pos
        end = data.index(b"\x00", pos)
        s = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
        return s

    def mapping() -> dict:
        nonlocal pos
        d: dict = {}
        while True:
            t = data[pos]
            pos += 1
            if t == 8:
                return d
            key = cstr()
            if t == 0:
                d[key] = mapping()
            elif t == 1:
                d[key] = cstr()
            elif t == 2:
                d[key] = struct.unpack_from("<I", data, pos)[0]
                pos += 4
            else:  # refuse to guess: rewriting would corrupt the file
                raise SteamError(f"unsupported value type {t} in shortcuts.vdf")

    try:
        return mapping()
    except (IndexError, ValueError, struct.error) as e:
        raise SteamError(f"shortcuts.vdf is malformed: {e}") from e


def dump_bin_vdf(d: dict) -> bytes:
    out = bytearray()

    def w(m: dict) -> None:
        for k, v in m.items():
            kb = k.encode("utf-8") + b"\x00"
            if isinstance(v, dict):
                out.extend(b"\x00" + kb)
                w(v)
                out.extend(b"\x08")
            elif isinstance(v, int):
                out.extend(b"\x02" + kb + struct.pack("<I", v & 0xFFFFFFFF))
            else:
                out.extend(b"\x01" + kb + str(v).encode("utf-8") + b"\x00")

    w(d)
    out.extend(b"\x08")
    return bytes(out)


# ---------------------------------------------------------------- text VDF
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')
_UNESC = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: _UNESC.get(m.group(1), m.group(0)), s)


def parse_text_vdf(text: str) -> dict:
    tokens = [(m.group(1), m.group(2)) for m in _TOKEN.finditer(text)]
    pos = 0

    def block() -> dict:
        nonlocal pos
        d: dict = {}
        while pos < len(tokens):
            s, brace = tokens[pos]
            if brace == "}":
                pos += 1
                return d
            key = _unescape(s)
            pos += 1
            s2, brace2 = tokens[pos]
            if brace2 == "{":
                pos += 1
                d[key] = block()
            else:
                d[key] = _unescape(s2)
                pos += 1
        return d

    return block()


def dump_text_vdf(d: dict) -> str:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    lines: list[str] = []

    def w(m: dict, depth: int) -> None:
        pad = "\t" * depth
        for k, v in m.items():
            if isinstance(v, dict):
                lines.append(f'{pad}"{esc(k)}"')
                lines.append(f"{pad}{{")
                w(v, depth + 1)
                lines.append(f"{pad}}}")
            else:
                lines.append(f'{pad}"{esc(k)}"\t\t"{esc(str(v))}"')

    w(d, 0)
    return "\n".join(lines) + "\n"


def _ci_child(d: dict, name: str) -> dict:
    """Get-or-create a child dict, matching existing keys case-insensitively."""
    for k, v in d.items():
        if k.lower() == name.lower() and isinstance(v, dict):
            return v
    d[name] = {}
    return d[name]


# ---------------------------------------------------------------- discovery
def find_steam_dir(override: str | None = None) -> Path:
    cands = [override, os.environ.get("STEAM_DIR"),
             Path.home() / ".local/share/Steam", Path.home() / ".steam/steam", Path.home() / ".steam/root"]
    for c in cands:
        if c and (Path(c) / "userdata").is_dir():
            return Path(c).resolve()
    raise SteamError("could not find a Steam install (looked for userdata/ in ~/.local/share/Steam and "
                     "~/.steam/steam); pass --steam-dir")


def find_user_dir(steam_dir: Path, user: str | None = None) -> Path:
    base = steam_dir / "userdata"
    if user:
        d = base / user
        if not d.is_dir():
            raise SteamError(f"no Steam user folder {d}")
        return d
    users = [d for d in base.iterdir() if d.is_dir() and d.name.isdigit() and d.name != "0"]
    if not users:
        raise SteamError("no Steam user accounts found in userdata/ (log in to Steam once first)")

    def recent(d: Path) -> float:
        f = d / "config" / "localconfig.vdf"
        return f.stat().st_mtime if f.exists() else 0.0

    return max(users, key=recent)  # several accounts: use the most recently active one


def steam_running() -> bool:
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    for p in proc.iterdir():
        if p.name.isdigit():
            try:
                if (p / "comm").read_text().strip() == "steam":
                    return True
            except OSError:
                continue
    return False


# ---------------------------------------------------------------- game details
_EXCLUDE = re.compile(r"(unins|uninst|setup|redist|vcredist|dxsetup|dotnet|crash|report|helper|"
                      r"installer|updater|cleanup|eac|easyanticheat|7z|vc_|directx|ue4prereq|"
                      r"unitycrash)", re.IGNORECASE)


def pick_exe(game_dir: Path) -> Path | None:
    """Heuristic: largest non-utility .exe, preferring shallower folders on ties."""
    best, best_key = None, None
    for p in game_dir.rglob("*"):
        if not (p.is_file() and p.suffix.lower() == ".exe") or _EXCLUDE.search(p.stem):
            continue
        if any(_EXCLUDE.search(part) for part in p.relative_to(game_dir).parts[:-1]):
            continue
        key = (p.stat().st_size, -len(p.relative_to(game_dir).parts))
        if best_key is None or key > best_key:
            best, best_key = p, key
    return best


def clean_name(raw: str) -> str:
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", raw)
    s = re.sub(r"[-–\s]*fitgirl( repack)?", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*\+.*$", "", s)  # "+ 5 DLCs", "+ Bonus OST"
    s = re.sub(r"\bv?\d+(\.\d+){1,}\w*\b", " ", s, flags=re.IGNORECASE)  # version numbers
    s = s.replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip(" -,._")
    return s or raw.strip()


def find_icon(game_dir: Path, exe: Path) -> Path | None:
    """Look for a shipped icon, else pull one out of the exe with icoutils (wrestool/icotool)."""
    for folder in (exe.parent, game_dir):
        sibling = [folder / (exe.stem + e) for e in (".png", ".ico")]
        for s in sibling:
            if s.is_file():
                return s
        icos = sorted(folder.glob("*.ico"), key=lambda p: p.stat().st_size, reverse=True)
        if icos:
            return icos[0]
    return extract_icon(exe, game_dir / "fitunpack-icon.png")


def extract_icon(exe: Path, dest: Path) -> Path | None:
    wrestool, icotool = shutil.which("wrestool"), shutil.which("icotool")
    if not (wrestool and icotool):
        return None
    with tempfile.TemporaryDirectory() as td:
        res, pngs = Path(td) / "res", Path(td) / "png"
        res.mkdir()
        pngs.mkdir()
        subprocess.run([wrestool, "-x", "--type=14", "-o", str(res), str(exe)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        icos = sorted(res.glob("*.ico"), key=lambda p: p.stat().st_size, reverse=True)
        if not icos:
            return None
        subprocess.run([icotool, "-x", "-o", str(pngs), str(icos[0])],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        best = max(pngs.glob("*.png"), key=lambda p: p.stat().st_size, default=None)
        if best is None:
            return None
        shutil.copyfile(best, dest)
        return dest


# ---------------------------------------------------------------- main entry
def shortcut_appid(quoted_exe: str, name: str) -> int:
    return (zlib.crc32((quoted_exe + name).encode("utf-8")) & 0xFFFFFFFF) | 0x80000000


def _backup(path: Path) -> None:
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + f".fitunpack-{int(time.time())}.bak"))


def add_game(game_dir: Path, name: str | None = None, exe: Path | None = None, icon: Path | None = None,
             proton: str | None = None, steam_dir: str | None = None, user: str | None = None,
             log=print) -> dict:
    game_dir = Path(game_dir).resolve()
    if steam_running():
        raise SteamError("Steam is running. Close it completely (Steam > Exit) and run this again, "
                         "otherwise Steam will overwrite the shortcut.")
    exe = Path(exe).resolve() if exe else pick_exe(game_dir)
    if exe is None or not exe.is_file():
        raise SteamError(f"could not find the game's .exe in {game_dir}; pass --exe")
    name = name or clean_name(game_dir.name if game_dir.name.lower() != "unpacked" else game_dir.parent.name)
    icon = Path(icon).resolve() if icon else find_icon(game_dir, exe)

    udir = find_user_dir(find_steam_dir(steam_dir), user)
    cfg = udir / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    sc_path = cfg / "shortcuts.vdf"
    data = parse_bin_vdf(sc_path.read_bytes()) if sc_path.exists() and sc_path.stat().st_size else {}
    shortcuts = data.setdefault("shortcuts", {})

    qexe = f'"{exe}"'
    appid = shortcut_appid(qexe, name)
    entry = {"appid": appid, "AppName": name, "Exe": qexe, "StartDir": f'"{exe.parent}"',
             "icon": str(icon) if icon else "", "ShortcutPath": "", "LaunchOptions": "",
             "IsHidden": 0, "AllowDesktopConfig": 1, "AllowOverlay": 1, "OpenVR": 0, "Devkit": 0,
             "DevkitGameID": "", "DevkitOverrideAppID": 0, "LastPlayTime": 0, "FlatpakAppID": "",
             "tags": {}}
    existing = next((k for k, v in shortcuts.items()
                     if isinstance(v, dict) and (v.get("appid") == appid or v.get("Exe") == qexe)), None)
    if existing is not None:
        shortcuts[existing].update({k: v for k, v in entry.items() if k != "tags"})
        action = "updated"
    else:
        idx = str(max((int(k) for k in shortcuts if k.isdigit()), default=-1) + 1)
        shortcuts[idx] = entry
        action = "added"
    _backup(sc_path)
    sc_path.write_bytes(dump_bin_vdf(data))

    if proton:
        set_proton(Path(find_steam_dir(steam_dir)), appid, proton)
        log(f"  compatibility tool '{proton}' set for the shortcut")
    return {"action": action, "name": name, "exe": exe, "icon": icon, "appid": appid,
            "shortcuts_file": sc_path, "proton": proton}


def set_proton(steam_dir: Path, appid: int, tool: str) -> None:
    path = steam_dir / "config" / "config.vdf"
    if not path.is_file():
        raise SteamError(f"{path} not found; cannot set a compatibility tool")
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = parse_text_vdf(text)
    if parse_text_vdf(dump_text_vdf(tree)) != tree:  # never rewrite a file we can't round-trip
        raise SteamError("config.vdf could not be safely rewritten; set Proton in the game's Steam "
                         "properties instead")
    node = tree
    for part in ("InstallConfigStore", "Software", "Valve", "Steam", "CompatToolMapping"):
        node = _ci_child(node, part)
    node[str(appid)] = {"name": tool, "config": "", "priority": "250"}
    _backup(path)
    path.write_text(dump_text_vdf(tree), encoding="utf-8")
