# Architecture

## Order of a run

`_main` in [cli.py](../../fitunpack/cli.py) runs these steps. Each can stop the run.

1. Parse the mode and locate `setup.exe`, archives and checksum lists.
2. Refuse an output folder that contains a source file.
3. Preflight: check that a decoder exists for every method.
4. Verify the archives against the supplied MD5 or SFV lists.
5. Select a backend per archive, estimate disk space, decode, check every file CRC
   and publish.
6. Reconstruct known layouts and check the installer MD5 manifest.
7. Optional: cleanup, PFS0/NSP export, Steam shortcut.

`--verify-final`, `--postprocess-only`, `--check-compatibility` and the report
options leave this sequence early or enter it late.

## Modules

| Area | Modules in `fitunpack/` |
| --- | --- |
| CLI, defaults, input discovery | `cli.py`, `config.py`, `scan.py` |
| Archive checksum lists and their states | `verify.py` |
| FreeArc metadata, file CRCs | `arc.py` |
| Codec registry and planner | `compatibility.py`, `status.py`, `variants.py` |
| Native pipeline, farc invocation | `native.py`, `filters.py` (delta) |
| Installation plan, `--doctor`, `--external` | `extract.py` |
| Optional workers and added decoders | `freearc.py`, `reconstruction.py`, `backends.py` |
| Build and cache of the bundled workers | `workers.py`, sources in `_native/` |
| Installer reports | `components.py`, `pe.py`, `_native/components.json` |
| Locks, publication, path safety | `workspace.py`, `safety.py` |
| Space, memory, progress, time limits, pause | `space.py`, `resources.py`, `progress.py`, `process.py`, `pause.py` |
| Colors and icons on a terminal | `terminal.py` |
| Final output | `postprocess.py`, `reconstruct.py`, `folder_frames.py`, `resource_map.py`, `recompress.py` |
| Cleanup | `cleanup.py` |
| Export and Steam | `pfs0_export.py`, `steam.py` |

Outside the package:

- [pfs0tool](../../pfs0tool) is standalone and imports nothing from fitunpack.
- [rust/recon](../../rust/recon) is the source of `fitunpack-recon`.
- [native](../../native) holds build scripts, probes and investigation notes.

## Exit codes

| Code | Meaning |
| ---: | --- |
| 0 | Success |
| 1 | Archive checksum failed, or no checksum list found |
| 2 | Usage error, unsafe output folder, missing decoder program, insufficient disk space |
| 3 | Compatibility, extraction, reconstruction, final check, cleanup or export failed |
| 4 | Steam step failed; the extracted files stay in place |
| 130, 143 | Ctrl+C, SIGTERM |

## Executable overrides

Tools are searched on `PATH`, after `--tools-dir`. A variable selects an exact file.

| Variable | Program |
| --- | --- |
| `FITUNPACK_INNOEXTRACT` | innoextract |
| `FITUNPACK_FARC` | farc. Automatic mode still requires the pinned SHA-256 |
| `FITUNPACK_SREP`, `FITUNPACK_DISPACK` | Stage decoders |
| `FITUNPACK_RECON`, `FITUNPACK_FREEARC` | Optional workers |
| `FITUNPACK_RZWB_HELPER` | Razor helper for `rzwb` |
| `FITUNPACK_HPATCHZ`, `FITUNPACK_FOLDER_ZSTD` | MKW reconstruction |
| `FITUNPACK_UNARC` | `--external` decoder |

Test variables are in [Validation and release](operations.md#tests).
