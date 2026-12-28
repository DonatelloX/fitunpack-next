"""Rebuild NCA resource maps that use a VCDIFF patch for their gap data."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .arc import ArchiveError
from .extract import find_tool
from .process import run_active
from .recompress import recompress
from .reconstruct import checked_path
from .resource_map import MAX_MAP_BYTES, MAX_OUTPUT, _bounded_read, assemble_resources, read_resource_map
from .verify import _hash_file

RECIPE = "work/work/fitgirl01.txt"
STEM = r"[0-9a-f]{32}\.nca"
DELTA = re.compile(
    rf'cmd /c ""fitgirl2-path\\work\\x\.exe" -f -d -s '
    rf'\.\.\\({STEM}\.sml) \.\.\\({STEM}\.sml\.x) '
    rf'\.\.\\({STEM}\.sml)&&del [^"\r\n]+"',
    re.ASCII | re.IGNORECASE,
)
COMPRESS = re.compile(
    r'cmd /c ""fitgirl2-path\\work\\fgpack\.exe" --max-file-size=160 COMPRESS '
    r'--compr ([19]) (\d{4}\.fgu)&&del \2"',
    re.ASCII | re.IGNORECASE,
)


@dataclass(frozen=True)
class Recipe:
    base: str
    patch: str
    result: str
    levels: dict


def read_recipe(path):
    lines = _bounded_read(path, MAX_MAP_BYTES).decode("ascii").splitlines()
    delta = DELTA.fullmatch(lines[0]) if lines else None
    if not delta:
        raise ArchiveError("unrecognized resource recipe VCDIFF declaration")
    base, patch, gaps = (name.lower() for name in delta.groups())
    if patch != f"{gaps}.x" or base == gaps:
        raise ArchiveError("inconsistent resource recipe VCDIFF paths")
    levels = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        match = COMPRESS.fullmatch(line)
        if not match:
            raise ArchiveError("unrecognized command in resource recipe")
        level, name = match.groups()
        if name.lower() in levels:
            raise ArchiveError(f"duplicate resource recipe entry: {name}")
        levels[name.lower()] = int(level)
    return Recipe(base, patch, gaps.removesuffix(".sml"), levels)


def matches(paths):
    """Recognize the archived half of this layout before reading the recipe."""
    return RECIPE in paths and any(
        re.fullmatch(rf"{STEM}\.sml", path) and f"{path[:-4]}.map" in paths
        for path in paths
    )


def rebuild(out, setup, innoextract, recipe, relative, expected, log):
    xdelta = find_tool("FITUNPACK_XDELTA3", ["xdelta3"])
    if not xdelta:
        raise ArchiveError("missing resource reconstruction dependency: xdelta3")
    target = checked_path(out, relative)
    if target.exists():
        raise ArchiveError(f"refusing to overwrite existing file: {target}")
    base = checked_path(out, recipe.base)
    target.parent.mkdir(parents=True, exist_ok=True)
    work = checked_path(out, ".fitunpack-native")
    work.mkdir(mode=0o700, exist_ok=True)

    with TemporaryDirectory(prefix="vcdiff-resource-", dir=work) as directory:
        folder = Path(directory)
        map_name = f"app/{recipe.result}.map"
        patch_name = f"app/{recipe.patch}"
        run_active(
            [innoextract, "--silent", "--output-dir", directory, "--include", map_name,
             "--include", patch_name, str(setup)], timeout=300,
        )
        mapping = read_resource_map(checked_path(folder, map_name))
        patch = checked_path(folder, patch_name)
        with patch.open("rb") as stream:
            if stream.read(4) != b"\xd6\xc3\xc4\x00":
                raise ArchiveError("resource patch does not have a VCDIFF header")
        gaps = folder / "target.sml"
        log("  applying VCDIFF to the archived resource gap data")
        run_active([xdelta, "-D", "-R", "-d", "-s", base, patch, gaps], timeout=600)
        sources = {}
        for item in mapping:
            if not re.fullmatch(r"temp/\d{4}\.szs", item.path):
                raise ArchiveError(f"unsupported mapped resource: {item.path}")
            name = Path(item.path).with_suffix(".fgu").name
            if name not in recipe.levels:
                raise ArchiveError(f"missing compression declaration: {name}")
            sources[item.path] = checked_path(out, f"temp/{name}")

        def encode(item):
            name, source = item
            output = folder / Path(name).name
            recompress(f"yaz0-level{recipe.levels[source.name]}", source, output, log=log)
            return name, output

        log(f"  recompressing {len(sources)} Yaz0 resources with the native worker")
        encoded = {}
        from .workers import worker

        worker("yaz0_level1", log)
        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
            for index, (name, output) in enumerate(pool.map(encode, sorted(sources.items())), 1):
                encoded[name] = output
                if index % 100 == 0:
                    log(f"  Yaz0 resources ready: {index}/{len(sources)}")
        resources = []
        for item in mapping:
            path = encoded[item.path]
            resources.append((item.offset, path, path.stat().st_size, 0))
        size = gaps.stat().st_size + sum(length for _, _, length, _ in resources)
        if not 0 < size <= MAX_OUTPUT:
            raise ArchiveError("reconstructed resource output exceeds size limit")
        with NamedTemporaryFile(dir=target.parent, prefix=".fitunpack-resource-", delete=False) as output:
            staged = Path(output.name)
            try:
                log(f"  assembling {len(resources)} resource spans, {size} bytes")
                with gaps.open("rb") as stream:
                    assemble_resources(output, stream, resources, size, [])
                output.close()
                if _hash_file(staged, "md5") != expected:
                    raise ArchiveError("reconstructed resource output does not match installer MD5")
                os.link(staged, target)
            finally:
                staged.unlink(missing_ok=True)
