"""Method-driven native extraction with explicitly versioned machine-code adapters."""

import configparser
from contextlib import ExitStack
import ctypes
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shlex
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from . import backends, bcm, families, freearc, oo2rec, rtool, clscodecs, xt09
from .arc import ArchiveError, _crc_table, extract_solid, inspect_archive, verify_file
from .filters import undelta_file
from ._native.xtool_restore import restore
from .process import run_active
from .progress import Progress
from .reconstruction import PCF_METHODS, connect
from .safety import check_archive_paths, metadata_digest
from .space import decoded_size, estimate_space, estimate_work_dir, format_space, same_filesystem
from .workers import worker
from .workspace import (
    ARCHIVE_SCRATCH, CLEANED_NAME, DECODED_SCRATCH, OWNER_NAME, PUBLISH_SCRATCH, WORK_NAME,
    WORK_SCRATCH, claim, locked, publish, read_json, work_folder,
    remove_scratch, same_content, share, supports_links, write_json,
)

PINS = {
    "razor": "a84ccbd5083f45bf2d085ad0942619033376d4c5ed17a9263a4f34826a14c550",
    "magic2": "d92f7c60256509f74e36d9b5aab041fe44999b1a3910d70aa83c9d01f062ea29",
    "lollypop": "2d32c4f4522bc62f63c7949313434f6ca0eaa6b65b44ee5aa8b6b877988b1aa8",
    "lollypop2": "10cf4fa3d991066c03725d143837c0b5bb2513f526bf182bec9da1ca06110a0b",
    "msc": "6d3d6b0ff25fd2ac2c8d478b068af55cb053d9b2c08c53964d6559c7c8b8047d",
    "xtool": "de09c5df6a732ad1a8060874c722fd0ef694e8be61acb1d12630a0d6e58e1531",
}


def pin(path, profile):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1 << 20):
            digest.update(data)
    if digest.hexdigest() != PINS[profile]:
        raise ArchiveError(f"unsupported {profile} helper version: {path.name}")


def _external_sections(ini):
    """Yield the method names and the section of each external decoder in arc.ini.

    One section can serve several methods: ``[External compressor:xt3,xt3p]``.
    """
    config = configparser.ConfigParser(interpolation=None, strict=False)
    config.read(ini, encoding="utf-8-sig")
    for section in config.sections():
        if section.lower().startswith("external compressor:"):
            names = [name.strip() for name in section.split(":", 1)[1].split(",")]
            yield config, section, [name for name in names if name]


def external_programs(ini):
    """Map each method name, in lower case, to the decoder program of its first section."""
    result = {}
    for config, section, names in _external_sections(ini):
        command = config.get(section, "unpackcmd", fallback="").strip()
        program = re.match(r'"([^"]*)"|(\S*)', command)
        program = program[1] or program[2] or ""
        for name in names:
            result.setdefault(name.lower(), PureWindowsPath(program).name.lower())
    return result


def external_xtools(ini):
    result = {}
    for config, section, names in _external_sections(ini):
        command = shlex.split(
            config.get(section, "unpackcmd", fallback=""), posix=False
        )
        if len(command) < 2 or command[1].lower() != "decode":
            continue
        path = PureWindowsPath(command[0].strip('"'))
        if path.name.lower() != "xtool.exe":
            continue
        if path.is_absolute() or path.drive or ".." in path.parts:
            raise ArchiveError("unsafe external codec path in arc.ini")
        result.update(dict.fromkeys(names, Path(*path.parts)))
    return result


def run(command, log, *, timeout=None, output=None):
    """Run a native command. Keep its messages in ``output`` unless it fails."""
    executable = shutil.which(str(command[0])) or command[0]
    command = [str(Path(executable).expanduser().resolve()), *map(str, command[1:])]
    log("  $ " + " ".join(command))
    if output is None:
        run_active(command, timeout=timeout)
        return
    try:
        with output.open("wb") as stream:
            run_active(command, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT)
    except (OSError, subprocess.SubprocessError):
        for line in _tail(output):
            log("  | " + line)
        raise
    finally:
        output.unlink(missing_ok=True)


def _tail(path, lines=15, limit=16384):
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - limit))
        return stream.read().decode("utf-8", "replace").splitlines()[-lines:]


@lru_cache(maxsize=1)
def native_checksum():
    crc = ctypes.CDLL(str(worker("crc"))).fitunpack_crc
    word = ctypes.c_uint32
    crc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, word, ctypes.POINTER(word))
    crc.restype = word

    @lru_cache(maxsize=2)
    def table(polynomial):
        return (word * 256)(*_crc_table(polynomial))

    return lambda data, polynomial, previous: crc(
        data, len(data), previous, table(polynomial)
    )


def copy_span(source, destination, offset, length):
    with source.open("rb") as stream, destination.open("xb") as output:
        stream.seek(offset)
        while length:
            data = stream.read(min(length, 4 << 20))
            if not data:
                raise ArchiveError("truncated archive data block")
            output.write(data)
            length -= len(data)


def rzwb_helper(helper_dir):
    configured = os.environ.get("FITUNPACK_RZWB_HELPER")
    if configured:
        return Path(configured).expanduser()
    filename = "rz-1.03.7-stdio.exe"
    embedded = helper_dir / filename
    if embedded.is_file():
        return embedded
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "fitunpack" / filename


def rzwb_span(source, offset, length):
    """Return the raw Razor span for the validated single-frame RZWB variant."""
    if offset < 0 or not 8 <= length <= (256 << 20) + 4:
        raise ArchiveError("RZWB frame exceeds size limits or is truncated")
    with source.open("rb") as stream:
        if offset + length > os.fstat(stream.fileno()).st_size:
            raise ArchiveError("truncated RZWB frame")
        stream.seek(offset)
        prefix = stream.read(8)
    if len(prefix) != 8 or prefix[4:] != b"CM(\x05":
        raise ArchiveError("unsupported RZWB signature")
    if int.from_bytes(prefix[:4], "little") != length:
        raise ArchiveError("unsupported RZWB frame length")
    return offset + 4, length - 4


def decode_rzwb(source, offset, length, target, helper, log):
    offset, length = rzwb_span(source, offset, length)
    if not helper.is_file():
        raise ArchiveError(
            "RZWB requires the compatible rz-1.03.7-stdio.exe "
            "(set FITUNPACK_RZWB_HELPER to an authorized copy)"
        )
    with TemporaryDirectory(prefix="rzwb-", dir=target.parent) as temp:
        work = Path(temp)
        image = work / "razor.exe"
        with helper.open("rb") as stream:
            # The pinned PE is smaller than 1 MiB. Bound reads even on a wrong path.
            with image.open("xb") as output:
                output.write(stream.read((1 << 20) + 1))
        pin(image, "razor")
        frame = work / "frame"
        copy_span(source, frame, offset, length)
        decoded = work / "decoded"
        try:
            run(
                [worker("razor", log), image, frame, length, decoded, "--rzwb"],
                log,
                timeout=14400,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise ArchiveError(f"RZWB decompression failed: {error}") from error
        decoded.replace(target)


FARC_COMMIT = "3ab222bc15e76434c08d64413d7edbf4e957ebc1"
FARC_SHA256 = "58fd130eac5f9179fbd983e08003872ce2c47d4899f16f4785610652ec1f8f66"


# The same revision with packaging/farc/xtl0-generations.patch applied. The first build
# lacked the xdelta3 corrections.
FARC_XTL0_SHA256 = (
    "83c66dbcaf3c0c14c3e7f721c309037d9eba3081be21b4a8bafd3b630562ae61",
    "84bad1314b324caa4baf1481a624dbf37d05b508d3dcdfcee4ef93a80a9cbb50",
)


def farc_revision(tool):
    """Describe a known farc build, or return None."""
    with open(tool, "rb") as stream:
        digest = hashlib.sha256(stream.read((16 << 20) + 1)).hexdigest()
    if digest == FARC_SHA256:
        return FARC_COMMIT
    return f"{FARC_COMMIT} + xtl0-generations.patch" if digest in FARC_XTL0_SHA256 else None


def pinned_farc(tool):
    return farc_revision(tool) is not None


def helper_names(info):
    paths = {
        entry.path.lower()
        for block in info.blocks
        for entry in block.files
        if not entry.is_directory
    }
    return paths if any(path.endswith("/xtool.exe") for path in paths) else set()


def extract_farc_archive(tool, archive, verified, info, log, *, ram_limit_mb=None, threads=None):
    """Run only farc's built-in archive decoder and publish a CRC-verified tree."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("FARC_")}
    archive = archive.resolve()
    with TemporaryDirectory(prefix="farc-", dir=verified.parent) as temp:
        staged = Path(temp) / "verified"
        help_text = subprocess.run(
            [tool, "extract", "--help"], cwd=temp, env=env,
            check=True, stdout=subprocess.PIPE, text=True,
        ).stdout
        command = [
            tool, "--crc-poly", f"0x{info.polynomial:08x}", "extract",
            "--verify-crc", "--overwrite", "error",
            "--output", str(staged.resolve()),
        ]
        if ram_limit_mb is not None:
            command.extend(["--ram-limit-mb", str(ram_limit_mb)])
        if threads is not None:
            command.extend(["--threads", str(threads)])
            # These pools ignore --threads. A LOLZ worker can hold a 512 MiB chunk.
            env.update(FARC_LOLZ_THREADS=str(threads), FARC_XTOOL_THREADS=str(threads))
        if "--no-postprocess" in help_text:
            command.append("--no-postprocess")
        command.append(str(archive))
        log("  $ " + " ".join(command))
        messages = Path(temp) / "farc.log"
        try:
            # Written to the terminal, the messages would break the live progress line.
            with messages.open("wb") as stream:
                subprocess.run(
                    command, cwd=temp, env=env, check=True, stdout=stream, stderr=subprocess.STDOUT
                )
        except subprocess.CalledProcessError as error:
            for line in _tail(messages):
                log("  | " + line)
            raise ArchiveError(f"{archive.name}: farc failed (exit {error.returncode})") from error
        expected = {}
        for block in info.blocks:
            for entry in block.files:
                path = Path(entry.path)
                if entry.is_directory:
                    if not (staged / path).is_dir():
                        raise ArchiveError(f"farc omitted archive directory: {entry.path}")
                else:
                    expected[path] = entry.size
        actual = {}
        for path in staged.rglob("*"):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ArchiveError(f"unexpected farc output: {path.relative_to(staged)}")
            if path.is_file():
                actual[path.relative_to(staged)] = path.stat().st_size
        if actual != expected:
            raise ArchiveError("farc output paths or sizes differ from the archive directory")
        if not staged.is_dir():
            raise ArchiveError("farc produced no output directory")
        staged.rename(verified)


def archive_identity(job, setup_id):
    """Name of the resume directory for one archive, setup and destination."""
    stat = job.archive.stat()
    fields = [str(job.archive.resolve()), stat.st_size, stat.st_mtime_ns, setup_id, job.subdir]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:24]


def is_complete(folder, digest):
    """Whether the folder holds the finished tree of this archive and no other."""
    record = read_json(folder / "complete.json")
    return (
        (folder / "verified").is_dir() and record.get("archive") == folder.name
        # Trees of earlier releases have no digest. Their name already covers the
        # archive path, size, time, setup and destination.
        and record.get("metadata", digest) == digest
    )


def cleaned_archives(work):
    """Identities of the archives whose resume data ``--cleanup`` removed."""
    try:
        cleaned = json.loads((work / CLEANED_NAME).read_text())["archives"]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {name for name in cleaned if isinstance(name, str)} if isinstance(cleaned, list) else set()


def has_saved_work(out, work_dir=None):
    """Whether resume data can make an archive usable without selecting a backend."""
    from .extract import find_tool

    work = work_folder(out, work_dir)
    if any(work.glob("*/complete.json")) or (out / WORK_NAME / CLEANED_NAME).exists():
        return True
    # Saved helpers replace innoextract.
    return not find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"]) and any(work.glob("helpers-*"))


def extract_native(
    jobs, out, setup, *, resume=True, log=print, farc=None, automatic=False, ram_limit_mb=None,
    keep_intermediate=False, progress=None, work_dir=None, threads=None, language=None,
):
    """Extract, publish and post-process. Return the manifest if it was verified."""
    if setup is None and farc is None and not automatic:
        raise ArchiveError(
            "native decoder profiles require setup.exe compression helpers"
        )
    for job in jobs:
        if Path(job.subdir).is_absolute() or ".." in Path(job.subdir).parts:
            raise ArchiveError("unsafe output subdirectory")
    record = out / WORK_NAME
    record.mkdir(mode=0o700, parents=True, exist_ok=True)
    progress = progress or Progress(log, enabled=False)
    # The output is always locked, so two work directories cannot write to it at once.
    with locked(record) as output_exclusive, ExitStack() as stack:
        work, exclusive = record, output_exclusive
        if work_dir is not None:
            work = work_folder(out, work_dir)
            work.mkdir(mode=0o700, parents=True, exist_ok=True)
            exclusive = stack.enter_context(locked(work))
            claim(work, out)
        return _Extraction(
            jobs, out, setup, work, record=record, resume=resume, log=progress.log, farc=farc,
            automatic=automatic, ram_limit_mb=ram_limit_mb, threads=threads,
            keep_intermediate=keep_intermediate, progress=progress, exclusive=exclusive,
            output_exclusive=output_exclusive, language=language,
        ).run()


class _Extraction:
    def __init__(self, jobs, out, setup, work, **options):
        from .compatibility import profile_id
        from .extract import find_tool

        self.out, self.setup, self.work = out, setup, work
        self.__dict__.update(options)
        self.infos = {
            job.archive: inspect_archive(job.archive, file_records=True) for job in jobs
        }
        for archive, info in self.infos.items():
            check_archive_paths(info, archive)
        self.digests = {archive: metadata_digest(info) for archive, info in self.infos.items()}
        # Helpers may be provided by any archive, regardless of its name or input order.
        self.jobs = sorted(jobs, key=lambda job: not helper_names(self.infos[job.archive]))
        self.setup_id = profile_id(setup)
        self.tool = find_tool("FITUNPACK_INNOEXTRACT", ["innoextract"])
        self.helpers = work / ("helpers-" + self.setup_id[:16])
        self.helper_roots = [self.helpers]
        self.aliases = None
        self.folders = {
            job.archive: work / archive_identity(job, self.setup_id) for job in jobs
        }

    def run(self):
        from .postprocess import finish_postprocessing, load_final_manifest, verify_final_manifest

        log = self.log
        if self.exclusive:
            remove_scratch(self.work, WORK_SCRATCH, log)
        if self.output_exclusive:
            if self.record != self.work:
                remove_scratch(self.record, WORK_SCRATCH, log)
            for folder in sorted({
                (self.out / job.subdir / entry.path).parent
                for job in self.jobs for block in self.infos[job.archive].blocks for entry in block.files
            }):
                if folder.is_dir() and not folder.is_symlink():
                    remove_scratch(folder, PUBLISH_SCRATCH, log)
        if self.resume and self.setup and self.tool and (
            {folder.name for folder in self.folders.values()} <= cleaned_archives(self.record)
        ):
            log("resume data was removed by --cleanup; checking the final output first")
            manifest = load_final_manifest(self.setup, self.tool)
            if manifest and verify_final_manifest(self.out, manifest, progress=self.progress).verified:
                log(f"FINAL_OUTPUT_VERIFIED {len(manifest)} installer MD5 checks")
                return manifest
            log("final output is not intact; extracting again")

        pending = [
            job.archive for job in self.jobs
            if not (self.resume and is_complete(
                self.folders[job.archive], self.digests[job.archive]
            ))
        ]
        output_size = sum(decoded_size(info) for info in self.infos.values())
        if not pending and self.jobs:
            log(f"resuming {len(self.jobs)} CRC-verified archives ({format_space(output_size)} restored)")
        backends = self.select_backends(pending)
        if self.work == self.record:
            split = ()
        else:
            log(f"  resume data: {self.work}")
            split = () if same_filesystem(self.work, self.out) else estimate_work_dir(
                self.jobs, self.infos, self.out, self.work, self.setup_id, backends,
                keep_intermediate=self.keep_intermediate,
            )
        estimates = split or (estimate_space(
            self.jobs, self.infos, self.out, self.setup_id, backends,
            keep_intermediate=self.keep_intermediate, links=supports_links(self.work, self.out),
        ),)
        for estimate in estimates:
            estimate.report(log)
        for estimate in estimates:
            estimate.require()

        self.progress.plan(output_size)
        for job in self.jobs:
            info, folder = self.infos[job.archive], self.folders[job.archive]
            resumed = job.archive not in pending
            self.progress.start_archive(job.archive.name, decoded_size(info), 0)
            if not resumed:
                self.decode(job.archive, info, folder, backends[job.archive])
            self.helper_roots.append(folder / "verified")
            self.publish(job, info, folder / "verified", resumed)
            self.progress.finish_archive()

        log("EXTRACTION_COMPLETED all decoded file CRCs verified")
        self.progress.plan(0)
        paths = (entry.path for info in self.infos.values() for block in info.blocks for entry in block.files)
        return finish_postprocessing(
            self.out, self.setup, self.setup_id, paths, run, log, progress=self.progress,
            language=self.language,
        )

    def prepare_native(self):
        if self.setup is None:
            raise ArchiveError("native decoder profiles require setup.exe compression helpers")
        if not self.helpers.exists():
            if not self.tool:
                raise ArchiveError("native extraction requires innoextract")
            with TemporaryDirectory(prefix="helper-stage-", dir=self.work) as directory:
                staged = Path(directory) / "helpers"
                command = [self.tool, "--output-dir", staged]
                names = ["arc.ini", "cls-magic2_x64.exe", "rz-1.03.7-stdio.exe",
                         *clscodecs.HELPERS.values()]
                if self.setup_id in rtool.PROFILES:
                    names.append(oo2rec.LIBRARY_NAME)
                for name in names:
                    command += ["--include", "tmp/" + name]
                run(command + [self.setup], self.log, output=Path(directory) / "innoextract.log")
                staged.mkdir(exist_ok=True)
                staged.rename(self.helpers)
        if self.setup_id in rtool.PROFILES:
            library = self.helpers / "tmp" / oo2rec.LIBRARY_NAME
            if not library.is_file() and self.tool:
                with TemporaryDirectory(prefix="helper-stage-", dir=self.work) as directory:
                    run([
                        self.tool, "--output-dir", directory, "--include",
                        f"tmp/{oo2rec.LIBRARY_NAME}", self.setup,
                    ], self.log, output=Path(directory) / "innoextract.log")
                    extracted = Path(directory) / "tmp" / oo2rec.LIBRARY_NAME
                    oo2rec.checked_library(extracted)
                    extracted.replace(library)
        return external_xtools(self.helpers / "tmp/arc.ini")

    def select_backends(self, pending):
        from .compatibility import archive_plans, blocked_message, declared_programs, forced_message

        if not self.automatic:
            pinned = bool(self.farc and pinned_farc(self.farc))
            if pinned:
                message = forced_message((archive, self.infos[archive]) for archive in pending)
                if message:
                    raise ArchiveError(message)
            return {
                archive: "native" if not self.farc or (
                    pinned and rtool.matches(self.setup_id, self.infos[archive])
                ) else "farc"
                for archive in pending
            }
        if not pending:
            return {}
        helper_error = None
        self.aliases = {}
        if self.setup is None:
            helper_error = "missing dependency (setup.exe)"
        elif not self.tool and not self.helpers.is_dir():
            helper_error = "missing dependency (innoextract)"
        else:
            try:
                self.aliases = self.prepare_native()
            except (OSError, ValueError, configparser.Error, subprocess.SubprocessError) as error:
                helper_error = f"installer metadata unavailable ({error})"
        programs = declared_programs(self.helpers)
        plans = [plan for plan in archive_plans(
            self.infos.items(), farc=self.farc, aliases=self.aliases,
            helper_dir=self.helpers / "tmp", helper_error=helper_error,
            setup_id=self.setup_id, mode="auto", programs=programs,
            # A verified archive can provide helpers whatever backend decoded it.
            completed=self.infos.keys() - set(pending),
        ) if plan[0] in pending]
        message = blocked_message(
            plans, farc=self.farc, helper_error=helper_error, programs=programs,
        )
        if message:
            raise ArchiveError(message)
        return {archive: selected for archive, selected, _ in plans}

    def decode(self, archive, info, folder, selected):
        log = self.log
        folder.mkdir(mode=0o700, exist_ok=True)
        verified, signature = folder / "verified", folder / "complete.json"
        if self.exclusive:
            remove_scratch(folder, ARCHIVE_SCRATCH, log)
        if verified.exists():
            # The completion record is written last: without it, this is a partial tree.
            if signature.exists() or self.exclusive:
                signature.unlink(missing_ok=True)
                shutil.rmtree(verified)
            else:
                raise ArchiveError(f"uncompleted verified directory exists: {verified}")
        signature.unlink(missing_ok=True)
        owner = {"archive": folder.name, "metadata": self.digests[archive]}
        if selected == "native":
            stages = {
                method: backend.format_version
                for block in info.blocks
                for method in block.method.split("+")
                if (backend := backends.find(method)) and backend.declared_program
            }
            if stages:
                owner["stage_decoders"] = stages
        if (folder / OWNER_NAME).exists() and read_json(folder / OWNER_NAME) != owner:
            log(f"{archive.name}: discarding stage checkpoints of another operation")
            remove_scratch(folder, DECODED_SCRATCH, log)
        write_json(folder / OWNER_NAME, owner)
        log(f"{archive.name}: selected {selected}")
        if selected == "farc":
            from .compatibility import methods

            chain = "+".join(dict.fromkeys(method.split(":", 1)[0] for _, _, _, method in methods(info)))
            self.progress.start_archive(archive.name, decoded_size(info), 1)
            with self.progress.stage(
                f"farc {chain}", input_size=archive.stat().st_size,
                output_size=decoded_size(info), children=True,
            ):
                extract_farc_archive(
                    self.farc, archive, verified, info, log,
                    ram_limit_mb=self.ram_limit_mb, threads=self.threads,
                )
        else:
            if self.aliases is None:
                self.aliases = self.prepare_native()
            payloads = [(index, block) for index, block in enumerate(info.blocks) if block.packed_size]
            stages = sum(len(block.method.split("+")) for _, block in payloads)
            self.progress.start_archive(archive.name, decoded_size(info), stages + 1)
            if any(entry.size for block in info.blocks if not block.packed_size for entry in block.files):
                raise ArchiveError("nonempty files in an empty data block")
            segments = [
                self.decode_block(archive, info, folder, index, block) for index, block in payloads
            ]
            partial = folder / "verified.partial"
            with self.progress.stage("file CRC", output_size=decoded_size(info)) as stage:
                extract_solid(
                    archive, segments, partial, crc_update=native_checksum(), on_bytes=stage.advance
                )
            partial.rename(verified)
        write_json(signature, {**owner, "files": sum(b.entries for b in info.blocks)})
        log(f"{archive.name}: all decoded file CRCs verified")
        if not self.keep_intermediate:
            # The verified tree holds the same bytes as the decoded stream.
            for path in folder.iterdir():
                if path.name.startswith(DECODED_SCRATCH):
                    path.unlink()

    def decode_block(self, archive, info, folder, index, block):
        """Run the remaining stages and return the decoded ``(path, offset, length)``."""
        current, offset, length = archive, block.offset, block.packed_size
        methods = list(reversed(block.method.split("+")))
        completed = -1
        if self.resume:
            for step in range(len(methods)):
                cached = folder / f"block-{index}-stage-{step}.bin"
                if cached.exists() and cached.with_suffix(".complete").exists():
                    completed, current = step, cached
            if completed >= 0:
                offset, length = 0, current.stat().st_size
                self.progress.skip_steps(completed + 1)
        for step, method in enumerate(methods):
            if step <= completed:
                continue
            if method.split(":", 1)[0] == "storing":
                self.progress.skip_steps(1)
                continue  # The stored bytes are read in place by the next consumer.
            target = folder / f"block-{index}-stage-{step}.bin"
            marker = target.with_suffix(".complete")
            marker.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            self.log(f"{archive.name}: native {method}")
            started = monotonic()
            expected = sum(entry.size for entry in block.files) if step == len(methods) - 1 else 0
            current = self.run_stage(
                method, current, offset, length, target, info, expected,
                folder / f"input-block-{index}.bin" if current == archive else None,
            )
            produced = target.stat().st_size
            if expected and produced != expected:
                raise ArchiveError(
                    f"{archive.name}: {method} produced {produced} bytes, expected {expected}"
                )
            marker.write_text("complete\n")
            elapsed = max(monotonic() - started, 1e-6)
            mib = produced / (1 << 20)
            self.log(
                f"{archive.name}: {method} {length} -> {produced} bytes, "
                f"{elapsed:.2f} s, {mib / elapsed:.2f} MiB/s"
            )
            # Keep only the newest completed intermediate for bounded disk use.
            if not self.keep_intermediate and current.parent == folder:
                current.with_suffix(".complete").unlink(missing_ok=True)
                current.unlink(missing_ok=True)
            current, offset, length = target, 0, target.stat().st_size
        return current, offset, length

    def xtool_worker(self, name):
        """Whether the XTL0 worker handles a method. Pinned MKW helpers keep their own decoder."""
        from .compatibility import CODECS, MKW_ALIASES

        if name in MKW_ALIASES or name in CODECS and name != "xt2u":
            return False
        ini = self.helpers / "tmp/arc.ini"
        candidate = families.resolve(name, external_programs(ini) if ini.is_file() else {})
        if not candidate or candidate.conflict:
            return False
        return candidate.alias != "SIMILAR" or candidate.declared

    def run_stage(self, method, current, offset, length, target, info, expected, packed_input):
        """Decode one stage. Return its input, which may be a copied archive span."""
        from .extract import find_tool

        log, folder = self.log, target.parent
        name = method.split(":", 1)[0]
        decoder_log = folder / "decoder.log"
        added = backends.find(method)

        def monitored(output_size=expected, children=True):
            return self.progress.stage(
                name, input_size=length, output_size=output_size, children=children
            )

        if added:
            with monitored():
                added.decode(current, offset, length, target)
        elif method == "zstdrec":
            from .zstdrec import restore as restore_zstdrec

            with monitored(children=False) as stage:
                restore_zstdrec(
                    current, offset, length, target, expected or max(512 << 20, decoded_size(info) * 4),
                    on_bytes=stage.advance,
                )
        elif method in rtool.METHODS and rtool.matches(self.setup_id, info):
            if offset or length != current.stat().st_size:
                raise ArchiveError(f"{method} requires a complete decoded checkpoint")
            library = self.helpers / "tmp" / oo2rec.LIBRARY_NAME
            with monitored() as stage:
                def progress(read, written):
                    stage.update(read=read, written=written)

                if method == "xt3d9a":
                    rtool.restore(current, target, library, expected, threads=min(self.threads or 4, 4), progress=progress)
                else:
                    oo2rec.restore(current, target, method, library, progress=progress)
        elif method == xt09.METHOD and xt09.matches(self.setup_id, info):
            with monitored():
                report = connect().restore_xt09_profile(
                    current, target, offset=offset, length=length, size=expected,
                )
            log(f"  fitunpack-recon xt09: SHA-256 {report['sha256']}")
        elif method in PCF_METHODS:
            # The worker identifies the span by its own header before it decodes.
            limit = max(512 << 20, decoded_size(info) * 4)
            with monitored():
                report = connect().decode(
                    "precomp", current, target, offset=offset, length=length,
                    **({"size": expected} if expected else {"maximum": limit}),
                )
            log(f"  fitunpack-recon precomp: SHA-256 {report['sha256']}")
        elif self.xtool_worker(name):
            limit = max(512 << 20, decoded_size(info) * 4)
            with monitored():
                # Records without a fixture are allowed: the file CRCs decide.
                report = connect().decode(
                    families.XTOOL.worker_backend, current, target, offset=offset, length=length,
                    unvalidated=True, **({"size": expected} if expected else {"maximum": limit}),
                )
            log(f"  fitunpack-recon xtool: SHA-256 {report['sha256']}")
        elif bcm.handles(method):
            limit = expected or max(512 << 20, decoded_size(info) * 4)
            command = [worker("bcm", log), current, offset, length, target, limit]
            with monitored():
                run(command, log, timeout=14400, output=decoder_log)
        elif freearc.handles(method):
            limit = expected or max(512 << 20, decoded_size(info) * 4)
            with monitored():
                freearc.decode(method, current, offset, length, target, maximum=limit)
        elif name in {"magic2", "magic2l"}:
            helper = self.helpers / "tmp/cls-magic2_x64.exe"
            pin(helper, "magic2")
            limit = max(512 << 20, decoded_size(info) * 4)
            # The worker limits its CPU time, which stops during a pause. The
            # shorter active-time limit applies here.
            command = [worker("magic2", log), helper, current, offset, length, target, limit, 86400]
            with monitored():
                run(command, log, timeout=14400, output=decoder_log)
        elif name in clscodecs.HELPERS:
            helper = self.helpers / "tmp" / clscodecs.HELPERS[name]
            pin(helper, name)
            if offset or length != current.stat().st_size:
                source = packed_input or folder / "packed-input.bin"
                source.unlink(missing_ok=True)
                copy_span(current, source, offset, length)
                current, offset = source, 0
            with monitored():
                clscodecs.decode(method, helper, current, target, log, output=decoder_log)
        elif name == "rzs":
            helper = self.helpers / "tmp/rz-1.03.7-stdio.exe"
            pin(helper, "razor")
            with current.open("rb") as stream:
                stream.seek(offset)
                prefix = stream.read(20)
            if len(prefix) != 20 or prefix[16:] != b"CM(\x05":
                raise ArchiveError("unsupported Razor framing")
            decoded, virtual = struct.unpack("<QQ", prefix[:16])
            if not 0 < decoded <= 512 << 20 or not 0 < virtual <= 128 << 20:
                raise ArchiveError("Razor profile size limit exceeded")
            transcript = folder / "razor-transcript.bin"
            transcript.unlink(missing_ok=True)
            copy_span(current, transcript, offset + 16, length - 16)
            command = [worker("razor", log), helper, transcript, virtual, target]
            with monitored(decoded):
                run(command, log, output=decoder_log)
            if target.stat().st_size != decoded:
                raise ArchiveError("Razor decoded size mismatch")
            transcript.unlink()
        elif name == "rzwb":
            worker("razor", log)
            with monitored():
                decode_rzwb(
                    current, offset, length, target, rzwb_helper(self.helpers / "tmp"), log
                )
        elif name in ("srep", "dispack070", "delta"):
            if packed_input:
                packed_input.unlink(missing_ok=True)
                copy_span(current, packed_input, offset, length)
                current = packed_input
            if name == "delta":
                with monitored(children=False) as stage:
                    undelta_file(current, target, progress=lambda read, written: stage.update(
                        read=read, written=written
                    ))
            elif name == "srep":
                srep = find_tool("FITUNPACK_SREP", ["srep"])
                if not srep:
                    raise ArchiveError(
                        "srep stage requires installed native srep (or FITUNPACK_SREP)"
                    )
                with monitored():
                    run([srep, "-d", current, target], log, output=decoder_log)
            else:
                dispack = find_tool("FITUNPACK_DISPACK", ["fitunpack-dispack"])
                if not dispack:
                    raise ArchiveError(
                        "dispack070 stage requires the fitunpack-dispack bridge "
                        "(or FITUNPACK_DISPACK)"
                    )
                with monitored():
                    run([dispack, current, target], log, output=decoder_log)
        elif name in self.aliases:
            relative = self.aliases[name]
            helper = next(
                (root / relative for root in self.helper_roots if (root / relative).is_file()), None
            )
            if helper is None:
                raise ArchiveError(f"codec dependency not extracted: {relative}")
            pin(helper, "xtool")
            if packed_input:
                packed_input.unlink(missing_ok=True)
                copy_span(current, packed_input, offset, length)
                current = packed_input
            bridge = worker("zstd_bridge", log)
            with monitored(children=False) as stage:
                restore(
                    current, target, helper.with_name("libzstd.dll"), worker_path=bridge,
                    progress=lambda read, written: stage.update(read=read, written=written),
                )
        else:
            raise ArchiveError(f"unsupported native method: {method}")
        return current

    def publish(self, job, info, verified, resumed):
        from .extract import output_layout

        records = {
            entry.path: entry for block in info.blocks for entry in block.files if not entry.is_directory
        }
        links = supports_links(self.work, self.out)
        destination = self.out / job.subdir
        layout = output_layout(self.setup_id, info)

        def intact(path, relative):
            entry = records.get(relative.as_posix())
            return entry and verify_file(
                path, entry, info.polynomial, crc_update=native_checksum(), on_bytes=stage.advance
            )

        # A resumed run rereads every file, which takes minutes for a large game.
        name = "resume CRC" if resumed else "publish"
        size = sum(entry.size for entry in records.values())
        with self.progress.stage(name, output_size=size) as stage:
            for path in sorted(verified.rglob("*")):
                relative = path.relative_to(verified)
                redirected = layout.get(relative.as_posix())
                target = (self.out / redirected) if redirected else (destination / relative)
                if any(parent.is_symlink() for parent in (target, *target.parents)):
                    raise ArchiveError(f"refusing symlink output: {target}")
                if path.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if target.exists():
                    if not target.is_file():
                        raise ArchiveError(f"refusing to overwrite existing file: {target}")
                    if os.path.samefile(path, target):
                        # Both names share their bytes, so compare with the archive CRC.
                        if resumed and not intact(path, relative):
                            raise ArchiveError(
                                f"{target} changed after extraction; move it away and rerun with --no-resume"
                            )
                        continue
                    if path.stat().st_size != target.stat().st_size or not same_content(path, target):
                        from .postprocess import existing_x2n_output

                        final = target.relative_to(self.out).as_posix()
                        if existing_x2n_output(self.out, final, self.setup, self.tool) and (
                            not resumed or intact(path, relative)
                        ):
                            continue
                        raise ArchiveError(f"refusing to overwrite existing file: {target}")
                    if links:
                        share(path, target)
                    continue
                if resumed and not intact(path, relative):
                    raise ArchiveError(f"resume data for {relative} changed; rerun with --no-resume")
                target.parent.mkdir(parents=True, exist_ok=True)
                publish(path, target, lambda copy: intact(copy, relative))  # noqa: B023 - called at once
