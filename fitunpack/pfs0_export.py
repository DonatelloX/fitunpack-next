"""Optional export of extracted files through the independent pfs0tool core."""

from fnmatch import fnmatchcase
import os
from pathlib import Path

from pfs0tool.writer import create
from pfs0tool.errors import Pfs0Error, SourceError
from pfs0tool.plan import CompanionPaths, plan_create

from .safety import export_conflict

DEFAULT_INCLUDE = ("*.nca",)
# A suspension of the process group must not count as slow disk activity.
MAX_GAP_SECONDS = 5.0


def find_source(out, include):
    """Return the only directory with matching files; never guess between several."""
    found = {}
    for folder, names, files in os.walk(out):
        names[:] = sorted(name for name in names if not name.startswith(".fitunpack"))
        count = sum(any(fnmatchcase(name, pattern) for pattern in include) for name in files)
        if count:
            found[Path(folder).relative_to(out).as_posix()] = count
    if not found:
        raise SourceError(f"no file matches {', '.join(include)} in {out}")
    if len(found) > 1:
        listing = "; ".join(f"{folder} ({count} files)" for folder, count in sorted(found.items()))
        raise SourceError(f"several directories match, choose one with --export-source: {listing}")
    return Path(out, next(iter(found)))


def export(out, *, source=None, include=(), manifest=None, output=None, overwrite=False,
           progress, log=print, sources=(), intermediates=()):
    """Pack the selected files unchanged. Raises Pfs0Error or OSError."""
    out = Path(out)
    output = Path(output).expanduser() if output else out / f"{out.name}.nsp"
    if manifest:
        plan = plan_create(output, manifest=manifest, base_dir=out)
    else:
        include = tuple(include) or DEFAULT_INCLUDE
        folder = out / source if source else find_source(out, include)
        if out.resolve() not in (folder.resolve(), *folder.resolve().parents):
            raise SourceError(f"export source is outside the output directory: {source}")
        plan = plan_create(output, input_dir=folder, include=include)
    if not plan.files:
        raise SourceError("no file was selected for the export")
    conflict = export_conflict(
        [file.source_path for file in plan.files], plan.paths.all(), sources,
        () if manifest else intermediates,
    )
    if conflict:
        raise SourceError(conflict)
    log(f"PFS0 export: {len(plan.files)} files, {plan.layout.container_size} bytes -> {plan.paths.output}")
    for file in plan.files:
        log(f"  {file.container_name} ({file.file_size} bytes)")
    with progress.stage("PFS0 export", output_size=2 * plan.layout.payload_size) as stage:
        def on_event(event):
            if event["event"] == "progress":
                stage.update(written=event["overall_bytes_processed"])
            elif event["event"] == "message":
                progress.log(f"  {event['message']}")

        result = create(
            plan, resume=CompanionPaths.of(output).checkpoint.exists(), overwrite=overwrite,
            on_event=on_event, max_gap=MAX_GAP_SECONDS,
        )
    for status in result.verified:
        log(status)
    log(f"PFS0_EXPORT_VERIFIED {result.path}")
    log("  completeness and authenticity of the contents were not checked")
    return result


__all__ = ["Pfs0Error", "export", "find_source"]
