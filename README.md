# fitunpack

fitunpack verifies and unpacks fitgirl repacks on Linux without
starting the Windows installer or using Wine. It checks the supplied archive
checksums before extraction, supports selective components and resumable runs,
and can optionally add the extracted game to Steam.

By default, fitunpack selects a verified decoder for each archive: the pinned
farc build or the built-in native pipeline. `--native`, `--farc` and
`--external` force one decoder.

## Requirements

- Linux and Python 3.9 or newer
- C and C++17 compilers (`cc` and `g++`), pthread support, and the system zstd
  headers and library
- `innoextract` for native extraction

Some bundled workers execute installer helper machine code and therefore require
Linux x86-64 (`x86_64`/`amd64`). fitunpack does not guarantee full extraction on
other Linux architectures.

Native bridges for CRC handling, Razor, magic2, zstd, and folder compression are
compiled when first needed and cached under
`$XDG_CACHE_HOME/fitunpack/bridges` or `~/.cache/fitunpack/bridges`. The main
bridge build does not use `make`.

Additional programs are required only when an archive reaches the corresponding
stage:

| Program | Executable | When it is needed |
| --- | --- | --- |
| innoextract | `innoextract` | Native extraction and installer metadata |
| farc | `farc` | Preferred decoder in automatic mode (pinned build only) and `--farc` |
| SREP | `srep` | SREP-compressed stages |
| fitunpack DisPack bridge | `fitunpack-dispack` | DisPack stages |
| HDiffPatch | `hpatchz` | Profile-based final reconstruction |
| FreeArc | `unarc` or `arc` | Optional `--external` extraction only |
| icoutils | `wrestool`, `icotool` | Optional Steam icon extraction |

`farc`, `srep`, `hpatchz`, and `fitunpack-dispack` are not installed by pipx.
Install them separately as described in [External tools](docs/tools.md).
Automatic mode accepts only one pinned farc build. Other tool versions are not
pinned, except for the MKW reconstruction worker; use packages suitable for your distribution and
review their licenses.

### Install common dependencies

Package availability varies by distribution. These examples install the common
dependencies; they do not provide the uncommon tools listed above.

Debian or Ubuntu:

```bash
sudo apt install pipx gcc g++ libzstd-dev innoextract
```

Fedora (some releases or enabled repositories may not provide every package):

```bash
sudo dnf install pipx gcc gcc-c++ libzstd-devel innoextract
```

Arch Linux:

```bash
sudo pacman -S --needed python-pipx gcc zstd innoextract
```

### Install fitunpack with pipx

From an existing source checkout:

```bash
pipx ensurepath
```

Restart the shell so the updated PATH takes effect, then run:

```bash
pipx install /absolute/path/to/fitunpack
fitunpack --help
fitunpack --doctor
```

Once the public repository and release tag exist, you can install from GitHub
with a URL like the one below. `OWNER` is a placeholder; this is not available
until the repository is published.

```bash
pipx install 'git+https://github.com/OWNER/fitunpack.git@v1.0.0'
```

fitunpack is not currently published on PyPI, so do not use an unqualified
`pipx install fitunpack` command.

## Use

Verify a repack before doing any extraction:

```bash
fitunpack /path/to/repack --verify-only
```

Extract it with automatic decoder selection:

```bash
fitunpack /path/to/repack
```

Output defaults to `/mnt/d/Games/<Game Name>`, a path meant for WSL2. On other
Linux systems, set your own. Standalone archives without an installer use
archive-named subdirectories. Set a path for one run with `-o`, or set `output_dir` in `~/.config/fitunpack/config.ini`:

```bash
fitunpack /path/to/repack -o /mnt/games/example
```

Useful options include:

- `--select PATTERN` to include matching optional or selective archives; repeat
  it or use `--select all`
- `--no-resume` to ignore saved extraction progress
- `--list` to show the planned archives and destinations without extracting
- `--inspect-archives` to inspect supported archive metadata without decoding
  payloads
- `--auto` to select an archive backend from the pinned farc and native profiles
  (the default)
- `--native` to force the built-in pipeline for every archive
- `--cleanup` to delete intermediates once the installer manifest is verified
- `--cleanup-dry-run` to list those files and the recoverable space, deleting nothing
- `--keep-intermediate` to keep every decoded stage file
- `--no-progress` to hide the stage, percentage and throughput
- `--check-compatibility` to list every blocking method and report codec and post-processing readiness for
  the chosen backend. See the [validation matrix](docs/next-validation.md).
- `--verify-final` to audit the installer MD5 manifest and distinguish missing,
  corrupt, intermediate and extra files
- `--postprocess-only` to resume supported reconstruction from extracted files.
  See the [Odyssey case](docs/odyssey-postprocess.md).
- `--work-dir DIR` to keep resume data and scratch outside the output, for example
  on ext4. `work_dir` in the configuration file does the same
- `--ram-limit-mb MIB` to limit the memory of fitunpack and all its workers. It
  needs cgroup v2 and a systemd user session
- `--threads N` to set the hashing threads (default 4) and, when given, the farc
  worker threads
- `--skip-verify` to extract without checking the supplied archive checksums
- `--final-manifest FILE` to choose the installer manifest used by `--verify-final`
- `--export-nsp` to pack selected output files unchanged into a PFS0/NSP container.
  The separate [`pfs0-tool`](docs/pfs0-tool.md) command creates, verifies and
  extracts such containers on its own
- `--farc-ram-limit-mb MIB` to set the SREP history budget in farc
- `--interactive-pause` to stop and resume the operation and its workers with **P** in a Linux terminal
- `--farc` to use an installed Rust `farc` while keeping fitunpack archive
  verification and archive-level resume. See [the farc evaluation](docs/farc-evaluation.md).
- `--external` to use an installed `unarc` or `arc` instead of the native
  pipeline

Run the same extraction command again to resume. Native intermediate state is
kept in `<output>/.fitunpack-native`, or under `--work-dir`; external extraction records completed
archives in `.fitunpack-state.json`.

`fitunpack --doctor` reports tool paths, farc version, recognized build commit,
and available codec registrations. Archive readiness also depends on the
verified binary profile and installer inputs.

## Developer wiki

The [agent wiki](docs/wiki/README.md) indexes implementation, compatibility,
testing and release procedures.

## Optional Steam shortcut

Close Steam completely before modifying its shortcut files, then use:

```bash
fitunpack /path/to/repack --add-to-steam --proton proton_experimental
fitunpack /path/to/extracted/game --steam-only
```

The Steam step is off by default. It preserves a timestamped backup, updates an
existing matching shortcut instead of duplicating it, and can also be configured
under `[fitunpack]` in `~/.config/fitunpack/config.ini` with `add_to_steam`,
`proton`, `steam_user`, `steam_dir`, and `output_dir`. A Steam failure leaves the
extracted files in place. This integration has not been verified against a real
Steam installation.

## Tool discovery and troubleshooting

Use `--tools-dir DIR` to search an additional directory first. The following
environment variables select exact executables:

- `FITUNPACK_INNOEXTRACT`
- `FITUNPACK_SREP`
- `FITUNPACK_DISPACK`
- `FITUNPACK_HPATCHZ`
- `FITUNPACK_UNARC` for optional external extraction
- `FITUNPACK_FARC`
- `FITUNPACK_FOLDER_ZSTD` for the MKW reconstruction worker
- `FITUNPACK_RZWB_HELPER` for the native `rzwb` helper

If a native stage reports a missing tool, install that tool separately or point
the corresponding variable at it. Windows PE helpers are rejected even when
renamed, and there is no Wine fallback.

### Disk space and cleanup

Before decoding, fitunpack prints the additional output space, the estimated
additional peak and the free space. A fully resumed extraction may need no
additional space. It stops if the output cannot fit and warns if only the peak
does not fit. Resume data and published files share their blocks through hard links
where the filesystem supports them, so a published file and its verified copy
change together. Edit a copy if you still need to resume.

```bash
fitunpack /path/to/repack --cleanup-dry-run -o /path/to/output
fitunpack /path/to/repack --verify-final --cleanup -o /path/to/output
```

Cleanup requires every MD5 in the installer manifest to match. It deletes resume
data of the selected archives and the inputs of a supported reconstruction. It
keeps the original archives, files in the manifest and anything it did not
create. Without an installer manifest, nothing is deleted.

The native pipeline supports the observed Razor, delta, DisPack, SREP, magic2,
and unwrapped XTL0/zstd stages. It does not reproduce arbitrary installer actions
or support every helper and stream variant. System zstd implementations can
produce bytes that differ from the patch input expected by a reconstruction
profile; fitunpack preserves the patch error and checks the final MD5 rather than
claiming universal compatibility.

Native workers are not a sandbox. Use fitunpack only with repacks you trust. It
never starts the installer, and it does not install DirectX, Visual C++ runtimes,
or other redistributables.

For the technical basis and currently verified scope, see the
[native decoder evidence](docs/native-decoder.md).
