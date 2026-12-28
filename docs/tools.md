# External tools

fitunpack relies on system-installed tools for stages the Python wheel cannot
handle on its own. Prefer an existing package from your distribution when one is
available. Otherwise, build the relevant upstream project by following its own
documentation and review its current license before use.

The [release instructions](release.md#costruire-e-installare-una-nuova-versione)
document the pinned farc revision and MKW encoder. Other tools may depend on
upstream interfaces that change between releases.

## farc

[farc](https://github.com/Enn3Developer/farc) is the preferred backend of the
default automatic mode. fitunpack searches for `farc` on PATH, or uses the
executable selected by `FITUNPACK_FARC`. It is optional: without it, automatic
mode uses the native pipeline for the archives that pipeline supports.

Automatic mode accepts only the build whose SHA-256 is pinned as `FARC_SHA256`
in [native.py](../fitunpack/native.py), from source revision `3ab222b`. A
different build, including one you compile yourself, normally has another digest
and is used only with an explicit `--farc`. See the
[build notes](farc-evaluation.md#validazione-del-commit-upstream) and check the
result with `fitunpack --doctor`.

[tools/build-farc.sh](../tools/build-farc.sh) builds farc from GitHub (Git, curl and
Rust 1.85 or newer) into `~/.local/libexec/fitunpack-next/farc-<commit>-local`:

```bash
tools/build-farc.sh            # the pinned revision
tools/build-farc.sh main       # or a tag or commit
```

It does not replace the installed farc. Automatic mode ignores the new build; try
it with `FITUNPACK_FARC=<path> fitunpack <repack> --farc` and compare the results
before pinning it.

## SREP

The native pipeline searches for `srep` on PATH, or uses the executable selected
by `FITUNPACK_SREP`.

Upstream source: <https://github.com/Intensity/srep>

Use a package supplied by your distribution if one exists. Otherwise, consult
the upstream build instructions. SREP licensing and redistribution rights must
be reviewed independently; this project does not bundle SREP or imply permission
to redistribute it.

## HDiffPatch

Profile-based final reconstruction searches for `hpatchz` on PATH, or uses the
executable selected by `FITUNPACK_HPATCHZ`.

Upstream source: <https://github.com/sisong/HDiffPatch>

Use a distribution package when available, or follow the upstream build
instructions. The MKW profile uses a worker linked against Zstandard 1.4.0
for its patch input. See the [worker build instructions](release.md#worker-zstandard-esatto-per-mkw).
fitunpack verifies the resulting package against the installer MD5.

## fitunpack-freearc

Optional decoder for the original FreeArc codecs, built from a pinned external
checkout with `native/build-freearc.sh`. fitunpack searches for it on PATH, or
uses the executable selected by `FITUNPACK_FREEARC`. Licenses in the FreeArc
sources are mixed, so neither sources nor binary are distributed. See the
[build steps and limits](installer-components.md#fitunpack-freearc).

## xdelta3

Resource reconstruction recipes can use a VCDIFF patch for the gap data.
Install Linux `xdelta3` on PATH or point `FITUNPACK_XDELTA3` at a local
executable. The reconstruction also uses the bundled native Yaz0 worker.

## innoextract

Reads Inno Setup installers, including for `--inspect-installer` and
`--component-report`. Version 1.9 supports Inno Setup up to 6.0.5. Select another
build with `FITUNPACK_INNOEXTRACT`.

Upstream source: <https://github.com/dscharrer/innoextract>

## fitunpack-dispack

DisPack stages require a companion executable named `fitunpack-dispack`. This is
the bridge from this repository, compiled against external FreeArc source, not an
unrelated application named `dispack`. FreeArc source is not
included in the repository or wheel and must remain outside the checkout.

The build requires `git` and a C++17 compiler. From any directory, create a
temporary build area, fetch FreeArc there, and compile the bridge from your local
fitunpack repository or source archive:

```bash
builddir=$(mktemp -d)
git clone https://github.com/mirror/freearc.git "$builddir/freearc"
g++ -std=c++17 -O2 \
  -I"$builddir/freearc" \
  /path/to/fitunpack/fitunpack/_native/dispack.cpp \
  -o "$builddir/fitunpack-dispack"
install -Dm755 "$builddir/fitunpack-dispack" \
  "$HOME/.local/bin/fitunpack-dispack"
```

Ensure `$HOME/.local/bin` is on PATH, or set
`FITUNPACK_DISPACK=$HOME/.local/bin/fitunpack-dispack`. The program accepts
exactly `INPUT OUTPUT`, matching fitunpack's DisPack stage interface.

This process downloads source code for compilation; it does not download or run
installer binaries. Review the current FreeArc component licenses before
building or redistributing the result. Changes to either source project may alter
the include layout or API, causing the unpinned build to fail.

## Profile-specific helpers

- `FITUNPACK_FOLDER_ZSTD` selects `fitunpack-folder-zstd`, the Zstandard 1.4.0
  worker of the MKW reconstruction.
- `FITUNPACK_RZWB_HELPER` selects the `rz-1.03.7-stdio.exe` helper for native
  `rzwb` decoding. Otherwise fitunpack uses the copy in the installer, then
  `$XDG_DATA_HOME/fitunpack` (default `~/.local/share/fitunpack`). Its SHA-256 is
  checked before use.

## Other tool locations

`FITUNPACK_INNOEXTRACT` selects `innoextract`. `FITUNPACK_UNARC` selects the
optional external FreeArc extractor. You can also pass `--tools-dir DIR` to
search that directory first for a single run.

Native workers and external codecs are unsandboxed. Install them from sources
you trust and use them only with trusted repacks. fitunpack does not execute the
Windows installer or use Wine.

## ZSTDrec

The `zstdrec` stage needs the Linux shared library from Zstandard 1.5.2
for byte-exact recompression. Build `libzstd` from the
[upstream v1.5.2 source](https://github.com/facebook/zstd/tree/v1.5.2)
and use `FITUNPACK_ZSTDREC_LIB` to select `libzstd.so.1.5.2`, or place it
in `~/.local/libexec/fitunpack-next/zstd-1.5.2/`. The stage requires
random access to its intermediate stream. Keep several GiB free on the
work filesystem for large samples.
