"""Run installer CLS codecs that have no Linux decoder, with Wine inside bubblewrap.

The programs come from the installer and are untrusted. Only the SHA-256 pins in
``native.PINS`` are run, without network and without access to the home folder.
The decoded files still have to match their FreeArc CRCs.
"""

import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .arc import ArchiveError

# Method name to helper file.
HELPERS = {
    "lollypop": "cls-lollypop_x64.exe",
    "lollypop2": "cls-lollypop2_x64.exe",
    "msc": "CLS-MSC.dll",
}
_LIBRARIES = {
    "kernel32": (
        "LoadLibraryA@4", "GetProcAddress@8", "CreateFileA@28", "ReadFile@20",
        "WriteFile@20", "GetStdHandle@4", "ExitProcess@4",
    ),
    "user32": ("wsprintfA",),
}
_HOST_TOOLS = ("clang", "lld-link", "llvm-dlltool")


def _tool(name):
    """Find a program, also under the versioned name that some distributions use."""
    found = shutil.which(name)
    if found:
        return found
    for version in range(30, 13, -1):
        found = shutil.which(f"{name}-{version}")
        if found:
            return found
    return None


def missing(method):
    """Name the programs a method needs and the system lacks."""
    names = ["wine", "bwrap", *(_HOST_TOOLS if method == "msc" else ())]
    return [name for name in names if not _tool(name)]


def _cache():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "fitunpack"


def _host(log):
    """Build the 32-bit Windows program that loads a CLS DLL. No Windows SDK is needed."""
    source = Path(__file__).parent / "_native/cls_host.c"
    digest = hashlib.sha256(source.read_bytes() + repr(_LIBRARIES).encode()).hexdigest()
    output = _cache() / "bridges" / digest / "clshost.exe"
    if output.is_file():
        return output
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        root = Path(directory)
        commands, libraries = [], []
        for library, symbols in _LIBRARIES.items():
            definition = root / f"{library}.def"
            definition.write_text(f"LIBRARY {library}.dll\nEXPORTS\n" + "\n".join(symbols) + "\n")
            libraries.append(root / f"{library}.lib")
            commands.append([
                _tool("llvm-dlltool"), "-k", "-m", "i386", "-d", definition, "-l", libraries[-1],
            ])
        commands.append([
            _tool("clang"), "--target=i686-pc-windows-msvc", "-O2", "-ffreestanding",
            "-fno-stack-protector", "-mno-stack-arg-probe", "-c", source, "-o", root / "host.obj",
        ])
        commands.append([
            _tool("lld-link"), "/subsystem:console", "/entry:start", "/nodefaultlib",
            "/machine:x86", "/safeseh:no", f"/out:{root / 'clshost.exe'}", root / "host.obj",
            *libraries,
        ])
        for command in commands:
            try:
                subprocess.run(command, check=True)
            except (OSError, subprocess.CalledProcessError) as error:
                raise ArchiveError(f"cannot build the CLS host ({error})") from error
        os.replace(root / "clshost.exe", output)
    log(f"  built CLS host {output}")
    return output


def _prefix(work, source, log):
    """Create the Wine prefix once. Wine hangs on a prefix whose creation was interrupted."""
    from .native import run

    prefix = _cache() / "wine-prefix"
    ready = prefix.with_name("wine-prefix.ready")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    with prefix.with_name("wine-prefix.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if ready.is_file() and prefix.is_dir():
            return
        ready.unlink(missing_ok=True)
        if prefix.exists():
            shutil.rmtree(prefix)
        prefix.mkdir()
        log("  creating the Wine prefix (first run only, a few minutes)")
        command = _sandbox(work, source)
        wine = command.pop()
        server = str(Path(wine).with_name("wineserver"))
        # wineserver -w returns after the registry has been written.
        script = '"$0" cmd /c exit && "$1" -w'
        run(command + ["/bin/sh", "-c", script, wine, server], log, timeout=900,
            output=work / "wineboot.log")
        ready.touch()


def _sandbox(work, source):
    """The bwrap command. Writable: the work folder and a Wine prefix of its own."""
    prefix = _cache() / "wine-prefix"
    command = [
        _tool("bwrap"), "--die-with-parent", "--new-session", "--unshare-all",
        "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--ro-bind-try", "/opt", "/opt",
    ]
    for name in ("/bin", "/lib", "/lib32", "/lib64", "/sbin"):
        if os.path.islink(name):
            command += ["--symlink", os.readlink(name), name]
        elif os.path.isdir(name):
            command += ["--ro-bind", name, name]
    command += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/home",
        "--bind", prefix, "/home/prefix", "--bind", work, "/work", "--ro-bind", source, "/work/in",
        "--chdir", "/work", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME", "/home", "--setenv", "WINEPREFIX", "/home/prefix",
        "--setenv", "WINEDEBUG", "-all",
        "--setenv", "WINEDLLOVERRIDES", "mscoree,mshtml,winedbg.exe=d",
        os.path.realpath(_tool("wine")),
    ]
    return command


def decode(method, helper, source, target, log, *, output):
    """Decode the file ``source`` to ``target``. The caller has checked the helper pin."""
    from .native import run

    name = method.split(":", 1)[0]
    absent = missing(name)
    if absent:
        raise ArchiveError(f"{name}: missing dependency ({', '.join(absent)})")
    with TemporaryDirectory(prefix="wine-stage-", dir=target.parent) as directory:
        work = Path(directory).resolve()
        shutil.copyfile(helper, work / helper.name)
        if name == "msc":
            shutil.copyfile(_host(log), work / "clshost.exe")
            program = ["/work/clshost.exe"]
        else:
            program = [f"/work/{helper.name}", "in", "out"]
        _prefix(work, source.resolve(), log)
        run(_sandbox(work, source.resolve()) + program, log, timeout=14400, output=output)
        if not (work / "out").is_file() or not (work / "out").stat().st_size:
            raise ArchiveError(f"{name}: the decoder wrote no output")
        os.replace(work / "out", target)
