# fitunpack-next agent guide

Start with the [agent wiki](docs/wiki/README.md) for entry points, invariants,
the validation matrix, and the WSL2 release procedure.

Run `FITUNPACK_TEST_FARC="$HOME/.local/bin/farc" python3 -m pytest -q`
before changing extraction, verification, or reconstruction. Without an
installed test binary the farc integration cases are skipped.

Check decoder readiness, archive checksum verification, extraction CRCs, and
final installer MD5 as separate results. Review the current evidence before
promoting a codec or reconstruction profile. Work on authorized data and keep
original archives, intermediates, and rollback installations available.

Work on `main`. Run `git config core.hooksPath .githooks` once: the hooks check every
commit and test every push. Do not bypass them with `--no-verify`.
