#!/bin/sh
# Build fitunpack-freearc from an external checkout of https://github.com/mirror/freearc.
# usage: build-freearc.sh FREEARC_CHECKOUT OUTPUT [--encoder]
# CXX selects a cross compiler, for example aarch64-linux-gnu-g++.
#
# The sources mix licenses (GPL for Tornado, most others state
# none), so neither the sources nor the binary are part of this repository.
set -eu
revision=71f3ab36df26401fff4301b4c8600a31a90d8da9
here=$(dirname "$(readlink -f "$0")")
source=$(readlink -f "$1")
output=$(readlink -m "$2")
mode=-DFREEARC_DECOMPRESS_ONLY
[ "${3:-}" = --encoder ] && mode=
found=$(git -C "$source" rev-parse HEAD)
if [ "$found" != "$revision" ]; then
    echo "expected freearc $revision, found $found" >&2
    exit 1
fi
if [ -n "$(git -C "$source" status --porcelain --untracked-files=no)" ]; then
    echo "$source has local changes" >&2
    exit 1
fi
objects=$(mktemp -d)
trap 'rm -rf "$objects"' EXIT
cp -r "$source/Compression" "$objects/Compression"
library="$objects/Compression"
# GRZip sizes a table of pointers as 32-bit words and overruns it on 64-bit
# systems. The stream format does not depend on the table.
lzp="$library/GRZip/LZP.c"
test "$(grep -c '(LZP_HT_Size+1)\*sizeof(uint32)' "$lzp")" = 2
sed -i 's/(LZP_HT_Size+1)\*sizeof(uint32)/(LZP_HT_Size+1)*sizeof(uint8 *)/' "$lzp"
flags="-std=gnu++11 -O2 -fpermissive -w -fno-strict-aliasing -fwrapv -fsigned-char
    -fstack-protector-strong -D_FORTIFY_SOURCE=2 -ffunction-sections -fdata-sections
    -DFREEARC_UNIX -DFREEARC_INTEL_BYTE_ORDER -DFREEARC_64BIT -D_FILE_OFFSET_BITS=64"
# PPMd relies on 32-bit pointers. Only a 32-bit reference encoder includes it.
ppmd=
[ -n "${FREEARC_32BIT:-}" ] && ppmd=PPMD/C_PPMD && flags="$flags -UFREEARC_64BIT -DWITH_PPMD"
# LZ4 is left out: this snapshot and liblz4 cannot read each other's blocks.
# TTA is left out: its decoder fails on real audio in 64-bit builds.
# No CLS, External, _Encryption, Delta or DisPack: fitunpack has its own
# decoders for the last two and must not run programs, plug-ins or ciphers.
for unit in Common CompressionLibrary 4x4/C_4x4 Dict/C_Dict GRZip/C_GRZip LZMA2/C_LZMA \
    LZMA2/C_BCJ LZP/C_LZP MM/C_MM $ppmd REP/C_REP Tornado/C_Tornado
do
    # shellcheck disable=SC2086
    "${CXX:-g++}" $flags $mode -c "$library/$unit.cpp" -o "$objects/$(basename "$unit").o"
done
# shellcheck disable=SC2086
"${CXX:-g++}" $flags $mode "-DFREEARC_REVISION=\"$(echo $revision | cut -c1-7)\"" -I "$objects" \
    "$here/../fitunpack/_native/freearc.cpp" "$objects"/*.o \
    -static -Wl,--gc-sections -pthread -s -o "$output"
echo "$output built from freearc $revision"
