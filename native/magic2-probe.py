"""Pinned, bounded real-input probe; output is partial and has no integrity claim."""

import hashlib
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

from fitunpack.workers import worker

if len(sys.argv) != 5:
    raise SystemExit(
        "usage: python3 native/magic2-probe.py IMAGE INPUT OFFSET PACKED_LENGTH"
    )
image, source = (Path(arg).resolve() for arg in sys.argv[1:3])
expected = "d92f7c60256509f74e36d9b5aab041fe44999b1a3910d70aa83c9d01f062ea29"
if hashlib.sha256(image.read_bytes()).hexdigest() != expected:
    raise SystemExit("magic2 image SHA-256 mismatch")


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))


with tempfile.TemporaryDirectory(prefix="magic2-probe-") as temporary:
    output = Path(temporary) / "partial.bin"
    result = subprocess.run(
        [str(worker("magic2")), str(image), str(source), *sys.argv[3:5], str(output)],
        cwd=temporary,
        capture_output=True,
        timeout=35,
        preexec_fn=limits,
    )
    print(result.stderr.decode(errors="replace"), end="")
    size = output.stat().st_size if output.exists() else 0
    print(f"exit={result.returncode} partial_output_bytes={size}")
    if size:
        print(
            "partial_output_sha256=" + hashlib.sha256(output.read_bytes()).hexdigest()
        )
    # Expected bounded stop is distinct from successful complete decoding.
    capped = (
        result.returncode == 2
        and size == 64 << 20
        and b"probe output cap reached" in result.stderr
    )
    if not capped:
        raise SystemExit("probe did not reach its expected bounded output stop")
    print("PASS bounded progress only; temporary partial output removed on exit")
