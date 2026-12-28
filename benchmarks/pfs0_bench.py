"""Measure PFS0 creation and verification with synthetic data.

    python3 benchmarks/pfs0_bench.py --work DIR [--output-dir DIR] \
        --sizes 100M 1G --buffers 256K 8M 64M
"""

import argparse
import json
import os
from pathlib import Path
import resource
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pfs0tool.writer import create
from pfs0tool.plan import plan_create
from pfs0tool.resources import MIB, parse_size


def make_sources(folder, total, files=4):
    folder.mkdir()
    block = os.urandom(16 * MIB)
    for index in range(files):
        remaining = total // files
        with open(folder / f"payload_{index:02d}.bin", "wb") as stream:
            while remaining:
                count = min(remaining, len(block))
                stream.write(block[:count])
                remaining -= count
            stream.flush()
            os.fsync(stream.fileno())
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def drop(folder):
    for path in folder.iterdir():
        with open(path, "rb") as stream:
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def interrupt(sources, output, buffer, checkpoint):
    """Kill a run at half of the writing phase and leave its partial data."""
    pid = os.fork()
    if pid == 0:
        def on_event(event):
            if event.get("phase") == "writing" and event["phase_percent"] >= 50:
                os.kill(os.getpid(), 9)

        create(plan_create(output, input_dir=sources), buffer_size=buffer,
               on_event=on_event, checkpoint_interval=checkpoint)
        os._exit(0)
    os.waitpid(pid, 0)


def measure(sources, output, buffer, checkpoint, events, resume=False):
    """Run in a child process, so that its peak memory is its own."""
    read_end, write_end = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_end)
        marks = {}

        def on_event(event):
            if event["event"] == "state":
                marks[event["state"]] = time.monotonic()

        started = time.monotonic()
        result = create(plan_create(output, input_dir=sources), buffer_size=buffer, resume=resume,
                        on_event=on_event, checkpoint_interval=checkpoint,
                        progress_interval=0.25 if events else 1e9)
        usage = resource.getrusage(resource.RUSAGE_SELF)
        io = dict(line.split(": ") for line in Path("/proc/self/io").read_text().splitlines())
        size = output.stat().st_size / MIB
        written = size - result.resumed_bytes / MIB
        os.write(write_end, json.dumps({
            "buffer_kib": buffer >> 10,
            "resumed_mib": result.resumed_bytes // MIB,
            "write_mib_s": round(written / (marks["WRITE_COMPLETED"] - marks["WRITING"]), 1),
            "verify_mib_s": round(size / (marks["PAYLOADS_VERIFIED"] - marks["VERIFYING_PAYLOADS"]), 1),
            "total_s": round(time.monotonic() - started, 2),
            "cpu_s": round(usage.ru_utime + usage.ru_stime, 2),
            "peak_rss_mib": round(usage.ru_maxrss / 1024, 1),
            "rchar": int(io["rchar"]), "wchar": int(io["wchar"]),
        }).encode())
        os._exit(0)
    os.close(write_end)
    with open(read_end, "rb") as stream:
        data = stream.read()
    if os.waitpid(pid, 0)[1] or not data:
        raise SystemExit("benchmark child failed")
    return json.loads(data)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True, type=Path, help="holds the synthetic sources")
    p.add_argument("--output-dir", type=Path, help="holds the containers (default: --work)")
    p.add_argument("--sizes", nargs="+", type=parse_size, default=[100 * MIB, 1024 * MIB])
    p.add_argument("--buffers", nargs="+", type=parse_size,
                   default=[parse_size(t) for t in ("256K", "1M", "4M", "8M", "16M", "32M", "64M")])
    p.add_argument("--checkpoint", type=float, default=5.0)
    p.add_argument("--no-events", action="store_true")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--resume", action="store_true", help="measure a resume after a kill at half of the data")
    args = p.parse_args()
    target = args.output_dir or args.work
    for size in args.sizes:
        if min(shutil.disk_usage(args.work).free, shutil.disk_usage(target).free) < 2.2 * size:
            print(json.dumps({"size_mib": size // MIB, "skipped": "not enough free space"}))
            continue
        with tempfile.TemporaryDirectory(dir=args.work) as work, \
                tempfile.TemporaryDirectory(dir=target) as out:
            sources = Path(work, "in")
            make_sources(sources, size)
            # Repetitions are interleaved, so that a slow period hits every buffer.
            for buffer in args.buffers * args.repeat:
                drop(sources)
                output = Path(out, "bench.pfs0")
                if args.resume:
                    interrupt(sources, output, buffer, args.checkpoint)
                    drop(sources)
                row = measure(sources, output, buffer, args.checkpoint, not args.no_events, args.resume)
                print(json.dumps({"size_mib": size // MIB, **row}), flush=True)
                output.unlink()


if __name__ == "__main__":
    main()
