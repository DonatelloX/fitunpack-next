#!/bin/sh
# Build farc from its repository into its own folder. The installed farc is not touched.
# Usage: tools/build-farc.sh [revision]    (default: the revision pinned by fitunpack)
# FARC_PREFIX, FARC_SOURCE and FARC_REPOSITORY override the folders and the repository.
set -eu
revision=${1:-3ab222bc15e76434c08d64413d7edbf4e957ebc1}
# The repository ignores *.bin, so a clone lacks the public Brotli dictionary (RFC 7932).
digest=20e42eb1b511c21806d4d227d07e5dd06877d8ce7b3a817f378f313653f35c70
repository=${FARC_REPOSITORY:-https://github.com/Enn3Developer/farc.git}
source=${FARC_SOURCE:-$HOME/.cache/fitunpack/farc-source}
prefix=${FARC_PREFIX:-$HOME/.local/libexec/fitunpack-next}

need() {
    command -v "$1" >/dev/null 2>&1 || { echo "build-farc: $1 is missing: $2" >&2; exit 1; }
}
need git "install git"
need curl "install curl"
need cargo "install Rust 1.85 or newer, for example with rustup (https://rustup.rs)"

[ -d "$source/.git" ] || git clone --quiet --no-checkout "$repository" "$source"
git -C "$source" fetch --quiet --tags origin
# A branch name means its state on the remote, not an old local branch.
commit=$(git -C "$source" rev-parse --verify --quiet "origin/$revision^{commit}" ||
    git -C "$source" rev-parse --verify "$revision^{commit}")
destination="$prefix/farc-$(printf %.7s "$commit")-local"
[ ! -e "$destination" ] || { echo "build-farc: $destination already exists" >&2; exit 1; }
git -C "$source" checkout --quiet --detach "$commit"

dictionary="$source/crates/farc-core/src/codecs/brotli/dictionary.bin"
if [ -d "$(dirname "$dictionary")" ] && [ ! -f "$dictionary" ]; then
    curl --fail --silent --show-error --location --output "$dictionary.part" \
        https://raw.githubusercontent.com/google/brotli/v1.1.0/c/common/dictionary.bin
    echo "$digest  $dictionary.part" | sha256sum --check --quiet
    mv "$dictionary.part" "$dictionary"
fi

(cd "$source" && CARGO_TARGET_DIR="$source/target" cargo build --release --locked --package farc)

mkdir -p "$destination"
cp "$source/target/release/farc" "$destination/farc"
cp "$source/LICENSE-MIT" "$source/LICENSE-APACHE" "$destination/"
echo "$commit" > "$destination/REVISION"
(cd "$destination" && sha256sum farc > SHA256SUMS)

echo "farc $commit built: $destination/farc"
echo "Automatic mode ignores this build. To try it:"
echo "  FITUNPACK_FARC=$destination/farc fitunpack /path/to/repack --farc"
