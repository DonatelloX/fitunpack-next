# Validation and release

## Tests

```bash
cd "$HOME/fitunpack"
FITUNPACK_TEST_FARC="$HOME/.local/bin/farc" python3 -m pytest -q \
  --basetemp "$HOME/.cache/fitunpack-pytest"
```

A full run needs more than 1 GiB of temporary space. By default pytest keeps the
folders of the last three runs in `/tmp`, which can fill a small tmpfs. Use a folder
only for `--basetemp`: pytest empties it at every start, so two runs cannot share it.

Each variable below is optional. Without it the related tests are skipped.

| Variable | Value |
| --- | --- |
| `FITUNPACK_TEST_FARC` | Installed pinned farc |
| `FITUNPACK_TEST_RECON` | `fitunpack-recon` built from the checked-out source. It needs version 0.3.0 for `xtool-scan` |
| `FITUNPACK_TEST_FARC_XTL0` | farc with [xtl0-generations.patch](../../packaging/farc/README.md) |
| `FITUNPACK_TEST_FREEARC` | `fitunpack-freearc` |
| `FITUNPACK_TEST_INSTALLER` | A public installer: [Inno Setup 6.0.5](../installer-components.md#fixture-e-test) |
| `PFS0_TEST_LARGE=1` | Enables tests that write several GiB |
| `PFS0_TEST_REFERENCE` | `build_pfs0`, described in the [PFS0 validation](../pfs0-validation.md) |

To run a decoder for ARM64, point its variable at a script that starts it through
`qemu-aarch64`. For `fitunpack-freearc`, put the emulator command in
`FITUNPACK_TEST_FREEARC_PREFIX` instead. The system call filter does not work under
emulation.

| Changed area | Tests in `tests/` |
| --- | --- |
| Routing, registry, preflight | `test_compatibility.py`, `test_registry.py`, `test_preflight.py` |
| Archive reader, farc, native stages | `test_arc.py`, `test_farc.py`, `test_filters.py`, `test_rzwb.py`, `test_native_metadata.py` |
| XTool, stored codec fixtures | `test_xtool_fixtures.py`, `test_xtool_generations.py`, `test_xtool_official.py`, `test_codec_fixtures.py` |
| Codec families, payload probe, receipts | `test_families.py`, `test_receipts.py` |
| Optional workers, installer reports | `test_recon_worker.py`, `test_recon_integrity.py`, `test_freearc_worker.py`, `test_components.py` |
| Bundled worker builds | `test_workers.py` |
| Path safety, work directory, memory limit | `test_safety.py`, `test_work_dir.py` |
| Pause, cancellation, progress | `test_pause.py`, `test_interrupt.py`, `test_progress.py`, `test_terminal.py` |
| Reconstruction, recompression, cleanup | `test_reconstruct.py`, `test_resource_map.py`, `test_recompress.py`, `test_cleanup.py` |
| CLI, checksum lists, `--external` | `test_fitunpack.py` |
| Steam shortcut | `test_steam.py` |
| PFS0 | `test_pfs0_*.py` |

## Commit and push gate

Enable the hooks once per clone. All worktrees of the clone share the setting:

```bash
git config core.hooksPath .githooks
```

| Hook | Checks |
| --- | --- |
| `pre-commit` | Staged paths and blobs, whitespace, lint and documentation links |
| `pre-push` | Content of every outgoing commit, including files removed later, then the test suite for each pushed tip |
| GitHub Actions | The **Source and tests** check runs on pull requests and pushes to `main` with read-only repository access |

`tools/check.sh` runs ruff with the rules in `pyproject.toml`, shellcheck, and a check of
the links between documents. It needs `ruff` 0.17.7 (`pipx install ruff==0.17.7`) and
`shellcheck`. The tests use the installed farc; the variables above enable the rest. Their
workers must match the source, or the descriptor tests fail. After a change in `rust/recon`
also run `cargo clippy --locked --no-deps -- -D warnings` there.

Fix what a hook reports instead of passing `--no-verify`.

The content gate blocks local scratch directories, game archives, Windows
decoder binaries, files above 1 MiB and recognizable credentials. It reports
the path and reason without displaying a matched credential. Public CI runs
the tests that can use repository fixtures. The local push gate also uses
installed decoders such as farc when available.

GitHub rulesets can require **Source and tests** before merging to `main`.
Local hooks run before upload. The GitHub workflow checks commits after upload.

## Diagnostic commands

None of these writes to the output folder. The JSON report goes to a new file.

```bash
fitunpack-next --doctor
fitunpack-next --codec-report
fitunpack-next /path/to/repack --check-compatibility
fitunpack-next /path/to/repack --check-compatibility --probe-payload
fitunpack-next /path/to/repack --verify-final -o /path/to/output
fitunpack-next /path/to/repack --cleanup-dry-run -o /path/to/output
fitunpack-next --backend-report
fitunpack-next /path/to/setup.exe --component-report --report-json report.json
```

`--probe-payload` can take minutes and more than 1 GiB of RAM. With little free RAM,
farc once failed on `/mnt/d` with `Cannot allocate memory`; the same archive decoded
from a copy on ext4. The cause is not established.

## Recording evidence

Put coverage, benchmarks and open checks in the
[validation report](../next-validation.md). Commit reproducible synthetic inputs and
sanitized findings. Keep local logs and samples in
`~/fitunpack-codec-work/validated`, outside Git, until their checksum results are
recorded.

## Releases

Follow the [release procedure](../release.md#costruire-e-installare-una-nuova-versione).
Check what is active before changing it:

```bash
readlink -f "$HOME/.local/bin/fitunpack-next"
fitunpack-next --version
git worktree list
```

- `fitunpack-next` is the launcher of the active versioned release. `fitunpack` is the
  command name in the package, and a separate pipx installation may own it.
- Build from a separate Git worktree: another session may be editing this checkout.
- Keep the previous virtualenv and its worker for rollback.
- farc is pinned to revision `3ab222b` and to the SHA-256 in
  [native.py](../../fitunpack/native.py). The
  [HDiff test patch](../../packaging/farc/hdiff-test-tag.patch) fixes the upstream
  synthetic tag writer. The upstream suite still lacks two patch reference files.

## Git remotes

`origin` is the upstream project. The remote named `private` points to the
public DonatelloX distribution repository.
Before pushing, check the visibility of the target and audit the commit for personal
data, proprietary helpers, archive contents, keys and cache files.
