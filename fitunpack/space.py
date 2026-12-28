"""Disk space needed by an extraction, derived from archive metadata."""

from dataclasses import dataclass
from pathlib import Path
import shutil

# Precompressed streams are larger than the files they restore. Both stage
# files of the validated MKW chain peaked at 107.4 GB for 24.1 GB of output.
PRECOMP_EXPANSION = 2.35
ZSTDREC_EXPANSION = 6  # Largest intermediate in the validated sample is 5.76 times the output.
GIB = 1 << 30


class SpaceError(RuntimeError):
    pass


def decoded_size(info):
    return sum(entry.size for block in info.blocks for entry in block.files)


def existing_parent(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return path


@dataclass(frozen=True)
class Estimate:
    folder: Path
    output: int  # Additional bytes that remain after extraction and reconstruction.
    peak: int  # Highest additional use, including temporary files.
    exact: bool  # False when the peak relies on a decoder expansion factor.
    links: bool
    label: str = ""

    @property
    def free(self):
        return shutil.disk_usage(existing_parent(self.folder)).free

    def report(self, log):
        free = self.free
        if self.output == 0 and self.peak == 0:
            log(f"disk space{self.label}: no additional space required, free {free / GIB:.2f} GiB")
            return
        log(
            f"disk space{self.label}: output needs {format_space(self.output)} more, estimated additional peak "
            f"{format_space(self.peak)}{'' if self.exact else ' (approximate)'}, free {free / GIB:.2f} GiB"
        )
        if not self.links and not self.label:
            log("  this filesystem has no hard links: verified files need a second copy")
        if self.output <= free < self.peak:
            log("  warning: free space is below the estimated peak; extraction may stop before the end")

    def require(self):
        if self.free < self.output:
            raise SpaceError(
                f"only {self.free / GIB:.2f} GiB free for {self.folder}; "
                f"the output needs {self.output / GIB:.2f} GiB"
            )


def format_space(size):
    return "<0.01 GiB" if 0 < size < GIB // 100 else f"{size / GIB:.2f} GiB"


def same_filesystem(left, right):
    return existing_parent(left).stat().st_dev == existing_parent(right).stat().st_dev


def estimate_work_dir(jobs, infos, out, work, setup_id, backends, *, keep_intermediate):
    """Estimate both filesystems when resume data and output are apart."""
    from .postprocess import reconstruction_space

    used = peak = missing = 0
    exact = True
    for job in jobs:
        info = infos[job.archive]
        missing += _missing(info, out, job.subdir, setup_id)
        backend = backends.get(job.archive)
        if backend is None:
            continue
        scratch, retained, approximate = (
            _native_peak(info, keep_intermediate=keep_intermediate)
            if backend == "native" else (decoded_size(info), 0, False)
        )
        exact = exact and not approximate
        peak = max(peak, used + scratch)
        used += decoded_size(info) + retained
        peak = max(peak, used)
    final, scratch = reconstruction_space(out, setup_id, infos.values())
    return (
        Estimate(work, used, peak, exact, False, " (work)"),
        Estimate(out, missing + final, missing + final + scratch, not scratch, False, " (output)"),
    )


def _missing(info, out, subdir, setup_id):
    from .extract import output_layout

    layout = output_layout(setup_id, info)
    destination = Path(subdir)
    return sum(
        entry.size for block in info.blocks for entry in block.files
        if not (out / layout.get(entry.path, destination / entry.path)).is_file()
    )


def _native_peak(info, *, keep_intermediate):
    """Return the stage peak of one archive and whether it is approximate."""
    decoded = decoded_size(info)
    finished = peak = kept = 0
    approximate = False
    for block in info.blocks:
        if not block.packed_size:
            continue
        names = [name.split(":", 1)[0] for name in reversed(block.method.split("+"))]
        names = [name for name in names if name != "storing"]
        if not names:
            continue
        result = sum(entry.size for entry in block.files)
        expansion = PRECOMP_EXPANSION if any(name.startswith("xt") for name in names) else 1
        if "zstdrec" in names:
            expansion = max(expansion, ZSTDREC_EXPANSION)
        largest = max(block.packed_size, int(result * expansion))
        approximate = approximate or len(names) > 1
        stages = [block.packed_size] + [largest] * (len(names) - 1) + [result]
        if keep_intermediate:
            kept += sum(stages)
            peak = max(peak, kept)
        else:
            peak = max(peak, finished + max(a + b for a, b in zip(stages, stages[1:])))
            finished += result
    # The decoded blocks coexist with the verified tree while it is written.
    return max(peak, (kept if keep_intermediate else finished) + decoded), kept, approximate


def estimate_space(jobs, infos, out, setup_id, backends, *, keep_intermediate, links):
    """Simulate the run. Archives missing from ``backends`` are already verified."""
    from .postprocess import reconstruction_space

    used = peak = output = 0
    exact = True
    for job in jobs:
        info = infos[job.archive]
        decoded = decoded_size(info)
        backend = backends.get(job.archive)
        missing = _missing(info, out, job.subdir, setup_id)
        if backend is None:
            copies = 0 if links else missing
            used += copies
            output += copies
            peak = max(peak, used)
            continue
        if backend == "external":
            used += missing
            output += missing
            peak = max(peak, used)
            continue
        retained = 0
        if backend == "native":
            scratch, retained, approximate = _native_peak(info, keep_intermediate=keep_intermediate)
            exact = exact and not approximate
        else:
            scratch = decoded
        peak = max(peak, used + scratch)
        # Equal published files are shared with the verified tree after a check.
        persistent = decoded if links else decoded + missing
        used += persistent + retained
        output += (missing if links else decoded + missing) + retained
        peak = max(peak, used)
    final, scratch = reconstruction_space(out, setup_id, infos.values())
    peak = max(peak, used + final + scratch)
    return Estimate(out, output + final, peak, exact and not scratch, links)
