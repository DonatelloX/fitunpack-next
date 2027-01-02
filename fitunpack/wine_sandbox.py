"""Filesystem isolation for local Windows stream decoders."""

from pathlib import Path


SYSTEM_PATHS = ("/usr/bin", "/usr/lib", "/usr/lib32", "/usr/lib64",
                "/usr/share/wine", "/bin", "/lib", "/lib32", "/lib64", "/etc/ld.so.cache")
SYSTEM_WINE_DIRS = ("/usr/bin", "/usr/lib", "/usr/lib32", "/usr/lib64")
PORTABLE_DIRS = ("bin", "lib", "lib32", "lib64", "share/wine")

# Bootstrap with separate streams so Wine setup cannot consume or corrupt payload data.
START_DECODER = r"""
set -eu
wine=$1
shift
timeout 90s "$wine" wineboot.exe -i </dev/null >&2
rm -f "$WINEPREFIX"/dosdevices/z:
ln -s /work "$WINEPREFIX"/dosdevices/w:
exec "$wine" "$@"
"""


def runtime_root(wine):
    """Recognize a system binary or a relocatable Wine distribution with bin/."""
    if str(wine.parent) in SYSTEM_WINE_DIRS or wine.is_relative_to("/usr/lib"):
        return None
    if wine.parent.name == "bin" and (wine.parent / "wineserver").is_file():
        return wine.parent.parent
    raise ValueError(f"unsupported Wine layout: {wine}; use system Wine or a portable Wine bin/wine")


def command(bwrap, wine, program, arguments):
    args = [
        bwrap, "--unshare-user", "--disable-userns", "--unshare-ipc", "--unshare-pid",
        "--unshare-net", "--unshare-uts", "--die-with-parent", "--new-session",
        "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/dev/shm",
        "--tmpfs", "/tmp", "--dir", "/home/wine", "--tmpfs", "/work",
    ]
    for path in SYSTEM_PATHS:
        args.extend(("--ro-bind-try", path, path))

    root = runtime_root(wine)
    search_path = "/usr/bin:/bin"
    if root is not None:
        for name in PORTABLE_DIRS:
            path = root / name
            if path.is_dir() and path.resolve().is_relative_to(root):
                args.extend(("--ro-bind", str(path), f"/wine-runtime/{name}"))
        wine = Path("/wine-runtime") / wine.relative_to(root)
        search_path = f"{wine.parent}:{search_path}"

    executable = "/work/" + program.name
    args.extend((
        "--ro-bind", str(program), executable,
        "--setenv", "HOME", "/home/wine", "--setenv", "WINEPREFIX", "/tmp/prefix",
        "--setenv", "PATH", search_path, "--setenv", "TMPDIR", "/tmp",
        "--setenv", "WINEDLLOVERRIDES", "mscoree,mshtml,winegstreamer,winemenubuilder.exe,explorer.exe=",
        "--chdir", "/work", "--", "/bin/sh", "-c", START_DECODER, "fitunpack-wine",
        str(wine), "W:\\" + program.name, *arguments,
    ))
    return args
