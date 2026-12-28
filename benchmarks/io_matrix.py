"""Compare input and output file systems with one reproducible synthetic workload.

Usage: python3 benchmarks/io_matrix.py RESULT.json --ext4 DIR --ntfs DIR LABEL=PYTHON ...

Each PYTHON belongs to an environment where fitunpack is installed. A private
folder is created under both directories and removed at the end. Needs srep and
farc. Every output is compared with the original bytes.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MIB = 1 << 20
# Accounting of finished children is inherited, so the wrapper sees the whole tree.
WRAPPER = """
import json, resource, subprocess, sys, time
start = time.monotonic()
code = subprocess.call(sys.argv[2:], stdout=subprocess.DEVNULL, stderr=open(sys.argv[1] + ".log", "w"))
wall = time.monotonic() - start
use = resource.getrusage(resource.RUSAGE_CHILDREN)
io = dict(line.split(": ") for line in open("/proc/self/io").read().splitlines())
json.dump(dict(exit=code, wall_s=wall, cpu_s=use.ru_utime + use.ru_stime, rss=use.ru_maxrss * 1024,
               read=int(io["rchar"]), written=int(io["wchar"])), open(sys.argv[1], "w"))
"""


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def drop(folder):
    """Write back and drop cached pages. DrvFS may keep some in Windows."""
    os.sync()
    for path in Path(folder).rglob("*"):
        if path.is_file():
            descriptor = os.open(path, os.O_RDONLY)
            os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
            os.close(descriptor)


def used(folders):
    seen, total = set(), 0
    for folder in folders:
        for path in folder.rglob("*"):
            try:
                info = path.lstat()
            except OSError:
                continue
            if path.is_file() and (info.st_dev, info.st_ino) not in seen:
                seen.add((info.st_dev, info.st_ino))
                total += info.st_blocks * 512
    return total


def pressure():
    """Microseconds in which some task of the whole system waited for I/O."""
    return int(Path("/proc/pressure/io").read_text().splitlines()[0].rpartition("=")[2])


def measure(command, folders, scratch):
    result, stop, peak = scratch / "result.json", threading.Event(), [0]

    def watch():
        while not stop.wait(0.3):
            peak[0] = max(peak[0], used(folders))

    thread = threading.Thread(target=watch)
    waited = pressure()
    thread.start()
    started = time.monotonic()
    subprocess.run([sys.executable, "-c", WRAPPER, str(result), *map(str, command)], check=True)
    os.sync()
    synced = time.monotonic() - started
    stop.set()
    thread.join()
    row = json.loads(result.read_text())
    if row["exit"]:
        raise SystemExit(Path(f"{result}.log").read_text()[-2000:])
    return {
        "wall_s": round(row["wall_s"], 1), "synced_s": round(synced, 1), "cpu_s": round(row["cpu_s"], 1),
        "io_wait_s": round((pressure() - waited) / 1e6, 1), "peak_rss_mib": row["rss"] // MIB,
        "read_mib": row["read"] // MIB, "written_mib": row["written"] // MIB,
        "peak_disk_mib": max(peak[0], used(folders)) // MIB,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("result", type=Path)
    parser.add_argument("releases", nargs="+", metavar="LABEL=PYTHON")
    parser.add_argument("--ext4", type=Path, required=True)
    parser.add_argument("--ntfs", type=Path, required=True)
    parser.add_argument("--mib", type=int, default=256)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--skip", nargs="*", default=[], choices=["copy", "farc", "native", "pfs0"])
    options = parser.parse_args()
    rows = []
    with tempfile.TemporaryDirectory(prefix=".fitunpack-io-", dir=options.ext4) as ext4, \
            tempfile.TemporaryDirectory(prefix=".fitunpack-io-", dir=options.ntfs) as ntfs:
        places = {"ext4": Path(ext4), "ntfs": Path(ntfs)}
        scratch = places["ext4"] / "scratch"
        scratch.mkdir()
        raw, packed = scratch / "data.bin", scratch / "raw.srep"
        release = ROOT / "benchmarks/release"
        subprocess.run([sys.executable, release / "gen.py", raw, str(options.mib)], check=True)
        subprocess.run(["srep", "-m3", raw, packed], check=True, capture_output=True)
        archive = scratch / "fg-01.bin"
        subprocess.run([sys.executable, release / "mkarc.py", packed, raw, "srep:m3", archive], check=True)
        expected = digest(raw)
        for place in places.values():
            (place / "in").mkdir()
            shutil.copyfile(archive, place / "in/fg-01.bin")
            (place / "in/setup.exe").touch()
            (place / "in/list.md5").write_text(
                f"{hashlib.md5(archive.read_bytes()).hexdigest()} *fg-01.bin\n")
            (place / "payload").mkdir()
            shutil.copyfile(raw, place / "payload/data.bin")
        environment = {"FITUNPACK_INNOEXTRACT": "/bin/true"}
        os.environ.update(environment)

        def run(label, work, source, target, command, output, folders):
            drop(places[source] / "in")
            drop(places[source] / "payload")
            row = {"release": label, "workload": work, "from": source, "to": target,
                   **measure(command, folders, scratch)}
            row["output_mib"] = options.mib
            row["mib_per_s"] = round(options.mib / row["synced_s"], 1)
            if output and digest(output) != expected:
                raise SystemExit(f"wrong output: {row}")
            rows.append(row)
            print(json.dumps(row), flush=True)

        for _ in range(options.repeat):
            for source in places:
                for target in places:
                    out, work = places[target] / "out", places["ext4"] / "work"

                    def clear():
                        for folder in (out, work):  # noqa: B023 - called at once
                            shutil.rmtree(folder, ignore_errors=True)

                    clear()
                    if "copy" not in options.skip:
                        out.mkdir()
                        run("-", "plain copy", source, target, [
                            "dd", f"if={places[source]}/payload/data.bin", f"of={out}/data.bin", "bs=4M",
                        ], out / "data.bin", [out])
                        clear()
                    for item in options.releases:
                        label, python = item.split("=", 1)
                        for mode in ("farc", "native"):
                            if mode in options.skip:
                                continue
                            command = [python, "-m", "fitunpack", places[source] / "in", f"--{mode}",
                                       "--no-progress", "-o", out]
                            run(label, mode, source, target, command, out / "data.bin", [out])
                            clear()
                            if target == "ntfs":
                                run(label, f"{mode}, ext4 work dir", source, target,
                                    [*command, "--work-dir", work], out / "data.bin", [out, work])
                                clear()
                        if "pfs0" not in options.skip:
                            out.mkdir()
                            run(label, "pfs0 create", source, target, [
                                python, "-m", "pfs0tool", "create", "--input-dir",
                                places[source] / "payload", "--output", out / "a.pfs0", "--quiet",
                            ], None, [out])
                            clear()
    options.result.write_text(json.dumps({
        "kernel": platform.release(), "cpus": os.cpu_count(), "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    main()
