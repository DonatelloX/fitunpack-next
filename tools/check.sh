#!/bin/sh
# Static checks and, with --tests, the test suite for one source tree.
# Usage: tools/check.sh [--tests] [TREE]
set -eu
tests=
if [ "${1:-}" = --tests ]; then tests=1; shift; fi
cd "${1:-$(dirname "$0")/..}"

need() {
    command -v "$1" >/dev/null 2>&1 || { echo "check: $1 is missing: $2" >&2; exit 1; }
}
need ruff "pipx install ruff==0.17.7"
need shellcheck "install the shellcheck package"

ruff check --no-cache --quiet --output-format concise .
shellcheck .githooks/* tools/*.sh native/*.sh rust/prepare.sh
python3 - <<'PY'
"""Relative links between the documents must resolve."""
import pathlib
import re
import sys

broken = [
    f"{page}: broken link {link}"
    for page in [*pathlib.Path("docs").rglob("*.md"), pathlib.Path("README.md"), pathlib.Path("AGENTS.md")]
    for link in re.findall(r"\]\(([^)#\s]+)", page.read_text(encoding="utf-8"))
    if "://" not in link and not link.startswith("mailto:") and not (page.parent / link).exists()
]
sys.exit("\n".join(broken) or None)
PY
[ -n "$tests" ] || exit 0

# Installed decoders enable more tests. Set the other variables of docs/wiki/operations.md
# yourself: their programs must match the source under test.
if [ -z "${FITUNPACK_TEST_FARC:-}" ] && [ -x "$HOME/.local/bin/farc" ]; then
    export FITUNPACK_TEST_FARC="$HOME/.local/bin/farc"
fi
mkdir -p "$HOME/.cache"
temp="$(mktemp -d "$HOME/.cache/fitunpack-gate.XXXXXX")"
trap 'rm -rf "$temp"' EXIT
python3 -m pytest -q -p no:cacheprovider --basetemp "$temp/pytest"
