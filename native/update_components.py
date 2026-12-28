"""Rebuild the file list of fitunpack/_native/components.json from official releases.

Usage: python3 native/update_components.py RELEASES

RELEASES holds the archives named in SOURCES, downloaded by hand. They are read
in memory: nothing is unpacked to disk or run. Families are edited in the JSON.
"""

import fnmatch
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fitunpack import pe

REGISTRY = Path(__file__).resolve().parent.parent / "fitunpack/_native/components.json"
GITHUB = "https://github.com"
SOURCES = {  # Local name: (release page, tag, version of the project's own files).
    **{f"xtool_{version}.zip": (f"{GITHUB}/Razor12911/xtool", tag, version) for version, tag in (
        ("0.6.6", "Older"), ("0.6.7", "Latest"), ("0.6.9", "069"), ("0.7.0", "070"),
        ("0.7.3", "073"), ("0.7.9", "079"), ("0.7.9_hotfix", "079"),
    )},
    **{f"precomp_{version}.zip": (f"{GITHUB}/schnaader/precomp-cpp", f"v{version}", version)
       for version in ("0.4.4", "0.4.5", "0.4.6", "0.4.7")},
    **{f"ytool-windows-{bits}.zip": (f"{GITHUB}/YadeWira/ytool", "v0.9.9q", "0.9.9q") for bits in ("x64", "x86")},
}
OWN = {"xtool": "xtool", "precomp": "precomp", "ytool": "ytool"}


def family_of(name, families):
    for family, details in families.items():
        if any(fnmatch.fnmatch(name.lower(), pattern) for pattern in details["filenames"]):
            return family
    return None


def main():
    registry = json.loads(REGISTRY.read_text())
    files, skipped = {}, set()
    for archive in sorted(SOURCES):
        path = Path(sys.argv[1], archive)
        repository, tag, version = SOURCES[archive]
        origin = hashlib.sha256(path.read_bytes()).hexdigest()
        with zipfile.ZipFile(path) as package:
            for entry in package.infolist():
                data = b"" if entry.is_dir() else package.read(entry)
                if not pe.is_mz(data):
                    continue
                name = PurePosixPath(entry.filename).name
                family = family_of(name, registry["families"])
                if family is None:
                    skipped.add(name)
                    continue
                image, digest = pe.parse(data), hashlib.sha256(data).hexdigest()
                own = OWN.get(family) == archive.split("_")[0].split("-")[0]
                record = files.setdefault(digest, {
                    "family": family, "filename": name, "sha256": digest,
                    "file_version": version if own else image.file_version,
                    "architecture": image.architecture,
                    "product_name": image.strings.get("ProductName", ""),
                    # A library bundled with another project has no known source revision.
                    "upstream_revision": tag if own else "",
                    "found_in": [],
                })
                source = {"release": f"{repository}/releases/tag/{tag}", "archive_sha256": origin}
                if source not in record["found_in"]:
                    record["found_in"].append(source)
    kept = [item for item in registry["files"] if "found_in" not in item]
    registry["files"] = kept + sorted(
        files.values(), key=lambda item: (item["family"], item["filename"].lower(), item["sha256"])
    )
    REGISTRY.write_text(json.dumps(registry, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(files)} files; without a family: {', '.join(sorted(skipped)) or 'none'}")


if __name__ == "__main__":
    main()
