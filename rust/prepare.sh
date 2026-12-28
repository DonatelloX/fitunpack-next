#!/bin/sh
# Fetch the pinned farc source. Its repository ignores *.bin, so a clean clone
# lacks the public Brotli dictionary (RFC 7932) that farc-core embeds.
set -eu
revision=3ab222bc15e76434c08d64413d7edbf4e957ebc1
digest=20e42eb1b511c21806d4d227d07e5dd06877d8ce7b3a817f378f313653f35c70
cd "$(dirname "$0")"
mkdir -p vendor
if [ ! -d vendor/farc ]; then
    git clone --quiet --no-checkout https://github.com/Enn3Developer/farc.git vendor/farc
fi
git -C vendor/farc checkout --quiet "$revision"
dictionary=vendor/farc/crates/farc-core/src/codecs/brotli/dictionary.bin
if [ ! -f "$dictionary" ]; then
    curl --fail --silent --show-error --location --output "$dictionary.part" \
        https://raw.githubusercontent.com/google/brotli/v1.1.0/c/common/dictionary.bin
    echo "$digest  $dictionary.part" | sha256sum --check --quiet
    mv "$dictionary.part" "$dictionary"
fi
echo "$digest  $dictionary" | sha256sum --check --quiet
echo "farc $revision ready"
