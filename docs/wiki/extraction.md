# Extraction and codec routing

## Backend selection

[compatibility.py](../../fitunpack/compatibility.py) holds the codec registry
`CODECS` and the planner `archive_plans`. Preflight, `--check-compatibility` and
`--auto` all use that planner.

- One backend decodes the whole chain of an archive. The order is pinned farc, then
  the native pipeline.
- The choice is made before any payload is decoded. If the chosen backend fails, the
  archive stops; no other decoder is tried.
- Methods are declared in compression order and applied in reverse.
- `--native`, `--farc` and `--external` force one backend for every archive. `--auto`
  uses only the pinned farc build; `--farc` also accepts other builds.
- Archives that provide helpers are processed before the archives that need them.

| Methods | `--auto` | Forced only |
| --- | --- | --- |
| `storing`, `delta`, `srep`, `dispack070`, `magic2`, `rzs`, `rzwb` | farc or native | |
| `magic2l` | native with the pinned Magic2 helper | |
| `lollypop`, `lollypop2`, `msc` | native, pinned installer codec in our own loader | |
| `4x4:b128mb:rzw` (exact string) | farc | |
| `4x4:bNmb:bcm` | native, bundled BCM 1.25 decoder ([bcm.cpp](../../fitunpack/_native/bcm.cpp), MIT) | |
| `xt4mkw1` to `xt4mkw5` | native, pinned MKW installer only | |
| `precomp`, `pref` | | native with `fitunpack-recon`, or farc |
| `lzma`, `tor`, `rep`, `mm`, `exe` | | native with `fitunpack-freearc`, or farc |
| `grzip`, `lzp`, `dict` | | native with `fitunpack-freearc` |
| `ppmd` | | farc |
| `xt` | XTool 0.9, 16 MiB profile of LEGO 2K Drive | fitunpack-recon |
| `xt2*`, `xt3*`, `xtl*`, `xtool*` | farc with an XTool declaration in `arc.ini` and payload validation during extraction | native with `fitunpack-recon`, or farc for archives without that declaration |
| `ktsr` | Rejected | Rejected |

LEGO Horizon Adventures uses the same profile for its `fg-01.bin`
(`rtool.PROFILES`); that archive has not been decoded completely yet. Its
`fg-04.bin` passed all four FreeArc CRCs with the BCM decoder.

For the pinned CrossWorlds archive, the planner selects the native Oodle 7
profile for `doodle9ma+doodle9ka+xt3d9a`. With `--farc`, the native profile
handles that archive and pinned farc handles the other archives. The installer
and archive metadata must match the profile. The Oodle library comes from the
installer and is checked before use.
The complete archive restored 8 Mermaid and 1,368 Kraken records in the two
outer stages. The restored NSP passed its FreeArc CRC and the installer MD5.

`4x4` around another codec follows that codec and is never automatic. Limits and
evidence are in the [compatibility matrix](../compatibility-matrix.md).

## farc

`extract_farc_archive` in [native.py](../../fitunpack/native.py) runs farc in an
isolated directory without inherited `FARC_*` variables, with the CRC polynomial of
the archive and `--verify-crc`. It adds `--no-postprocess` when farc offers it:
reconstruction belongs to fitunpack. File names and sizes must match the archive
directory before the tree is accepted.

## Native pipeline

`run_stage` in `native.py` dispatches one method. The installer helpers `magic2` and
`razor` run as machine code, only on x86-64 Linux and only with the pinned SHA-256.
Every decoded file must match its FreeArc CRC before publication.

### Installer CLS codecs

`lollypop`, `lollypop2` and `msc` have no Linux decoder, so the installer's own
codec runs, only with the SHA-256 values in `native.PINS`.

- `lollypop` and `lollypop2` are 64-bit console programs that take `input output`.
  [clsexe.cpp](../../fitunpack/_native/clsexe.cpp) loads them natively, starts
  their entry point and lets them open only those two files. They crash on
  truncated input, so probe them with a complete stream.
- `msc` is a 32-bit CLS DLL.
  [clsmsc.cpp](../../fitunpack/_native/clsmsc.cpp) loads it and passes it
  FreeArc's callback; it can open no file. It is built with `g++ -m32 -nostdlib`
  on the shared base [pe32.hpp](../../fitunpack/_native/pe32.hpp).

Wine is not used. [clscodecs.py](../../fitunpack/clscodecs.py) picks the runner.

Evidence: `fg-01.bin` (`srep+msc+lollypop2`, 4 files) and `fg-04.bin`
(`srep+dispack070+delta+lollypop`, 4 files) of the Spider-Man: Shattered
Dimensions installer passed all file CRCs under Wine, before the native loaders, on 2026-12-29; `fg-04.bin`
passed them with the native loader on 2026-12-30.
A clean installation of all six archives of that installer, with no Wine, then passed
every file CRC, its patches and 401 installer MD5 checks on 2026-12-30.

### RTool Oodle profile

[rtool.py](../../fitunpack/rtool.py) restores `xt3d9a`. A record with flag 2
holds a nested XTL0 stream: rebuild its records, then compress only the sized
part of the result (`[u32 size][data][u32 0]`). LEGO Horizon Adventures has 207
such records in `fg-01.bin`.

### XTool

- `xt4mkw1–5` map to the `mkw1`, `mkw2`, `mkw3`, `mkw2` and `mkw4` helpers. The
  planner requires the exact installer and an archive that declares the helpers.
  Their SHA-256 is checked at run time.
  [xtool_restore.py](../../fitunpack/_native/xtool_restore.py) then restores XTL0
  streams with correction frames.
- The names `xt` and `xt2u` do not identify a container. Use `classify` in
  [xtool_format.py](../../fitunpack/_native/xtool_format.py) on the decoded prefix:
  `xt09`, `xtl0-guid` or `xtl0`.
- Read the [promotion criteria](../xtool-families.md#decisione) before changing
  `experimental`. A truncated sample is not evidence of a decoder defect.
- For a bounded check of a real sample, use the
  [prefix probe](../../native/inspect-xt-prefix.rs). A prefix does not verify the
  complete stream.

### Precomp

`precomp` and `pref` go to `fitunpack-recon`, which checks the PCF header before
decoding. The client rejects any other API version. See the
[worker contract](../recon-worker.md).

### FreeArc codecs

[freearc.py](../../fitunpack/freearc.py) is the client of `fitunpack-freearc`.

- The worker is built outside the repository with
  [build-freearc.sh](../../native/build-freearc.sh) and is never distributed: the
  upstream licenses are mixed.
- Decoding runs in a child process without file, program or network access. Do not
  remove this: the original decoders crash or hang on damaged input.
- `lzp`, `dict`, `rep`, `mm` and `exe` have no internal checksum. Exit status 0
  proves nothing until the FreeArc CRC has been checked.
- PPMd, TTA and LZ4 are excluded after failed tests. Read the
  [method table](../installer-components.md#metodi) before adding one.

### ktsr

Pokopia's `fg-01.bin` requires both the keyed `ktsr` worker and legacy XTool
codec 0. The installer bundles separate Windows executables for these stages
and declares their pipe commands in `arc.ini`. The current backends stop this
archive at compatibility checking. The independent `fg-02.bin` has 38
CRC-verified files. See the [Pokopia case](../pokopia-case.md).

## Local stage decoders

`--stage-decoders` adds explicitly configured stream decoders to automatic
planning. Prefer Linux binaries. Wine can run an authorized Windows original
for comparison. The installer declaration identifies the program, and the
local manifest pins the executable and supplies its arguments. The native
pipeline checks the decoded files before publication.
See [setup and troubleshooting](stage-decoders.md).

## Codec families

[families.py](../../fitunpack/families.py) handles method names that `CODECS` does
not list, such as `xt3u`. A `CodecFamily` holds the aliases and prefixes that the
backend routes, the programs `arc.ini` may name, and the evidence for each record
type. To add a family, append one to `FAMILIES`. A new alias of a known family
needs no code.

- A name never enables a decoder. `resolve` returns a candidate, and `arc.ini` can
  contradict it: it gives `xt3d9` to `rtool.exe`, while farc would route that name
  to XTool.
- `--check-compatibility --probe-payload` decodes the start of a block in memory
  through `fitunpack-recon xtool-scan` and lists its records. It writes no files,
  but needs worker 0.3.0 and can take minutes and more than 1 GiB of RAM.
- If `arc.ini` declares XTool and pinned farc routes the alias to its XTool decoder,
  `--auto` can attempt the entire chain when farc supports the other methods.
  The decoder checks the payload during extraction. The output is accepted after
  the file CRC checks pass.
- A default-mode run from the checkout exercised this path on an installer with
  `xt3u`. All three archives passed extracted-file CRC checks and all 1,497
  installer MD5 entries matched. Archive checksum verification was skipped
  because the test input lacked an archive checksum manifest.
- One validated archive covers only its record types. The complete `xt3u` archive
  holds only LZ4HC records, so it proves nothing about other `xt3*` archives.
- In `--native` mode `xtool_worker` sends these methods to the worker, which checks
  every record before it decodes. Complete archives from official FreeArc, XTool
  0.7.9 and SREP prove this path in `tests/xt3u_official`. XTool 0.7.3 archives mostly
  need the patched farc: see the
  [results by decoder](../xtool-families.md#prova-su-archivi-ufficiali-di-prova-2026-12-16).
- LZ4HC options of the two XTool layouts can have the same value. The worker accepts
  those records, and the restored size and the CRC decide.

Read the [xt3u case and record matrix](../xtool-families.md#caso-xt3u) before
changing the evidence in `XTOOL.subcodecs` or in
[xtl0.rs](../../rust/recon/src/xtool/xtl0.rs): the two lists must agree.

### LEGO 2K Drive XTool 0.9

The pinned installer and FreeArc directory identify the `xt` profile for
`fg-01.bin`. Automatic extraction selects the native pipeline. Magic2 and SREP
produce a 16 MiB-chunk XTool stream whose records use zlib (0 and 2) or Reflate
(1). The reconstruction worker checks the solid size and its pinned SHA-256,
and fitunpack checks each extracted file against the original archive CRC.
The real archive validated all 122 files. Other `xt` profiles still require
their own validation.

## Adding or promoting a codec

1. Add the `CODECS` entry with `experimental=True` and the evidence level that the
   tests prove. Describe stream variants in
   [variants.py](../../fitunpack/variants.py).
2. Add the native decoder in `run_stage`, or register an authorized external one
   through [backends.py](../../fitunpack/backends.py). Registration needs a license.
   A keyed transformation also needs an authorization; a protected one is refused.
3. Bound the output size and reject unknown framing before decoding.
4. Add fixtures made by an independent encoder, plus truncated and altered input.
5. Update the [compatibility matrix](../compatibility-matrix.md) and the table above.
6. Remove `experimental` only after a complete, authorized real archive has passed
   every file CRC. For farc, also set `farc_validated`.

## Method states and preflight

[status.py](../../fitunpack/status.py) defines every state. `validation_level` records
the evidence behind a codec; the planner assigns a state per backend.

| Planner state | Meaning |
| --- | --- |
| `SUPPORTED`, `SUPPORTED_WITH_PROFILE` | Automatic mode has an established decoder for the method |
| `DECODER_VALIDATION_PENDING` | Automatic mode can attempt XTool with farc and check the payload during extraction |
| `FRAMING_UNSUPPORTED` | Known container that this backend cannot parse |
| `DECODER_UNAVAILABLE` | This backend has no decoder for the method |
| `MISSING_DEPENDENCY` | Installing a tool would help |
| `UNKNOWN_ALIAS` | The name resembles a family, but no decoder takes it |
| `KNOWN_FAMILY_UNVALIDATED` | A family decoder takes the name; the payload was not read |
| `EXPERIMENTAL` | Every record seen in the payload has a decoder |
| `UNSUPPORTED_VERSION`, `UNSUPPORTED_SUBCODEC` | Some records of the payload have no decoder |

Use the `PROTECTED_TRANSFORMATION` class only when the protective purpose is documented.

`report_lines` lists every method of a chain with all the blocking reasons. It
serves `--check-compatibility`, the preflight and the extraction planner.

The preflight runs before the archive checksum pass. It reads CRC-checked metadata
and the installer helpers, and creates no output. `--auto` stops on any archive
without a backend. `--native`, and `--farc` with the pinned build, stop only on
methods that the registry rejects. The preflight is skipped when:

- completed archives or a cleanup record exist, because those archives need no
  decoder. The planner checks the pending ones after the checksum pass;
- innoextract is missing but an earlier run saved the installer helpers;
- the metadata is damaged, so that the checksum pass reports the cause;
- `--verify-only`, `--inspect-archives`, `--external` or an unpinned `--farc` is used.

## Archive verification receipts

[receipts.py](../../fitunpack/receipts.py) saves the result of each archive checksum
pass under `$XDG_STATE_HOME/fitunpack/receipts` (default `~/.local/state`), never
next to the archives.

- Archives are read again unless `--reuse-verification` is given. `--verify-only`
  always reads them.
- A change of path, size, mtime, ctime, inode or checksum list invalidates a
  receipt. A failed result is never reused.
- A reused result is reported as `ARCHIVE_VERIFIED_PREVIOUSLY`, apart from
  `ARCHIVE_VERIFIED`. The CRCs of extracted files are always checked.

## Installer components

`--inspect-installer`, `--component-report` and `--backend-report` use
[components.py](../../fitunpack/components.py).
[components.json](../../fitunpack/_native/components.json) holds the families, the
decoder programs and the known files. [pe.py](../../fitunpack/pe.py) reads
executables without loading them.

- Nothing from an installer is run. Files are extracted to a temporary folder.
- Only a SHA-256 in the registry identifies a file. A declared product or a file
  name gives a candidate with `NOT_VALIDATED`.
- The registry drives reports only. It never selects a decoder.
- Edit families and backends in the JSON. Regenerate the file list with
  [update_components.py](../../native/update_components.py).

### Magic2l su stream grandi

Oltre la soglia `ldmfMaxMemoryUsage` il decoder lolz salva la sua finestra in un
file temporaneo, tramite la libreria C dell'EXE che il caricatore nativo non
inizializza. `magic2.cpp` sostituisce le cinque funzioni di file (indirizzi validi
per l'immagine fissata) con equivalenti Linux. Il file `<output>.window` viene
rimosso alla fine. Nessun uso di Wine: verificato su `fg-03.bin` di Spider-Man
Shattered Dimensions.
