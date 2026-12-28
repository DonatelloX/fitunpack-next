# Native decoder investigation: Mario Kart World repack

> **Historical evidence:** This document records an investigation performed with
> earlier source-tree and tool snapshots. Those versions are evidence identities,
> not current installation requirements. The current runtime packages its worker
> sources and uses system dependencies; see [External tools](tools.md).

## Result

The built-in reader decodes and checksum-validates FreeArc footer and directory
control blocks. It supports `storing` and the observed raw-LZMA metadata method
`lzma:mfbt4:d1m`, with standard CRC32 or this repack's custom polynomial.
The native pipeline uses these declarations to decode each block in reverse
codec order. All three supplied archive payloads were decoded and their
individual file CRCs verified. The `--inspect-archives` command itself only
checks metadata.

All three archives passed their shipped MD5 list. The installed native
`unarc` (`UnArc 0.60RC`, Arch package `unarc-git r1.adc333d-1`) fails before
decompression with `descriptor failed CRC check`.

## Evidence and reproduction

`innoextract` extracted embedded installer files; REA/Ghidra statically
decompiled the supplied DLL. The Linux workers invoke selected codec routines
from hash-pinned images without running Windows entry points, the installer, or
Wine. Static traces were verified separately by decoding the archive payloads.

Artifact identities (SHA-256):

- `setup.exe`: `91706091e346dd0ebfa0218f7423f94de73f96c45058b9fc29d4ab890e4fd21a`
- embedded `tmp/unarc.dll`: `7ded3fb8947e3b42c157de34ac8a6340c75cbea54bc44a949c4e5124c72f14bc`

REA used Ghidra 12.1.4, profile digest
`6140685e5b2aef0801e1b3678e4af523eb266d71cc53a4aca16fd4ab39a02890`.
The host Ghidra/JDK were incompatible with that provider; compatible temporary
Ghidra/JDK installations were used without changing global configuration.

1. Error string at `0x610cb4c0` references archive reader `FUN_61084830`.
   REA trace Evidence: `ev_b5b9543b8bb4a24cd0c27b3e0fa8bd855c54f80f38cb530d2dd3440f9aba4654`.
2. That reader checks the final descriptor with `FUN_61090df0`, which calls
   `FUN_61090ce0` with initial value `0xffffffff` and complements the result.
   REA decompilation Evidence:
   `ev_9674fa4a526346de8ac72da39f8bcdc3ab0cda9b78bcdf273c603dbc40486020`.
3. `FUN_61090ce0` uses a CRC lookup table initialized by `FUN_61090b44`.
   The initializer starts with `0xedb88320` and transforms it using 8,938 bytes
   from `DAT_610cbb90` (DLL file offset `0x4a590`), producing **`0x0895171b`**.
4. A separate Python reproduction of that initializer yielded matching stored
   descriptor CRCs on all three real archives. The same polynomial also validated
   their decompressed footer and directory blocks. Checksums are enforced, not bypassed.

The cached native unarc source's `ArcStructure.h` supplied the matching FreeArc
container layout; the DLL trace established this variant's checksum difference.
The new reader is a small Python implementation of that format, with bounded
metadata reads and decompression. It does not load the DLL.

## Confirmed payload declarations

| Archive | Entries (including directories) | Nonempty data block method |
| --- | ---: | --- |
| `fg-01.bin` | 1787 | `xt4mkw2+xt4mkw3+xt4mkw4+xt4mkw5+xt4mkw1+srep:m3yf+magic2` |
| `fg-02.bin` | 53 | `srep:m3yf+dispack070+delta+rzs` |
| `fg-03.bin` | 12 | `srep:m3yf+dispack070+delta+rzs` |

These are compression-order declarations. The pipeline finds the helper archive
by its file entries rather than its name, decodes it first, and then resolves
xtool aliases from `arc.ini`.

The installer's `arc.ini` maps xt4mkw1/2/3 to mkw1/2/3's xtool.exe,
xt4mkw4 to mkw2's xtool.exe, and xt4mkw5 to mkw4's xtool.exe, each using
`decode -t100p - -`. The SREP helper contains `SREP 3.93a beta`; the magic2
helper contains `lolz (ldmf)`. Strings alone do not prove binary compatibility
with another implementation. `rzs` is mapped to `rz-1.03.7-stdio.exe e -y $stdio$`
in the installer's arc.ini. `records.inf` contains numeric rows, not paths or an
INI extraction plan. Final assembly is therefore enabled only by a setup-identity
profile, not by interpreting installer commands.

## Verified output and scope

- `fg-01.bin`: all five XTL0 layers restored, including zstd correction frames;
  **24,127,273,288** solid bytes and all per-file archive CRCs verified.
- `fg-02.bin` and `fg-03.bin`: Razor, delta, DisPack and SREP stages restored;
  **194,412,613** and **18,517,001** solid bytes respectively, all per-file
  archive CRCs verified.
- The installer's separate final-output MD5 list matches 38 of 39 entries
  against the extracted files. The exception is `games/MKW.nup`: the archived
  `MKW.nup` passes its archive CRC, but the installer modifies it after extraction.
  The profile reproduces the `new.x5n` patch inputs by compressing folder `1` at
  zstd level 9 and folder `2` at level 8. It uses locally built zstd 1.4.0 from
  `native/zstd-1.4.0` and HDiffPatch 4.12.2 from
  `native/hdiffpatch-source`.
- The resulting real assembled package was **23,368,463,054 bytes** and was
  independently verified against the installer MD5. This establishes that
  assembled artifact, but does not claim that a new clean integrated run of the
  whole CLI has finished. The main CLI remains responsible for shipped-archive
  verification before the native extraction and profile-specific reconstruction.

Simply patching CRC32 in native unarc would get past the first failure, but would
not implement these codecs. The project therefore does not silently patch archives
or skip CRC checks. Linux tool discovery and execution reject `.exe` and PE/MZ
helpers, including renamed PE files; user-provided scripts/external extractors
remain responsible for the subprocesses they themselves launch.
