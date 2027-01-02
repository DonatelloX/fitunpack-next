from pathlib import Path

from fitunpack.wine_sandbox import command


def test_portable_wine_mounts_only_runtime_and_selected_executable(tmp_path):
    runtime = tmp_path / "wine"
    (runtime / "bin").mkdir(parents=True)
    (runtime / "bin/wineserver").touch()
    (runtime / "lib").mkdir()
    program = tmp_path / "scratch/decoder.exe"
    args = command("/usr/bin/bwrap", runtime / "bin/wine", program, ["literal arg"])

    mounts = {
        args[index + 1]: args[index + 2]
        for index, option in enumerate(args)
        if option in {"--ro-bind", "--ro-bind-try"}
    }
    assert {source: mount for source, mount in mounts.items() if Path(source).is_relative_to(tmp_path)} == {
        str(runtime / "bin"): "/wine-runtime/bin",
        str(runtime / "lib"): "/wine-runtime/lib",
        str(program): "/work/decoder.exe",
    }
    assert {"--unshare-net", "--unshare-pid", "--clearenv", "--die-with-parent"} <= set(args)
    assert "--bind" not in args
    assert args[-3:] == ["/wine-runtime/bin/wine", "W:\\decoder.exe", "literal arg"]
