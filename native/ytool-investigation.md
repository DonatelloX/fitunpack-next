# Ytool feasibility for the recovered xtool layers

## Result

The requested `fpc-migration` branch was cloned into `native/ytool-source` and
pinned at detached commit `de169fc9680f67ad91418709e257af816a2b46b9`
(Git tree `cc17033ca17b8ee430fd91b4103d6cbff3e79100`). Its source version is
**ytool 0.9.9p**, in `ytool.dpr:127`.

**This branch is not an xtool-container-compatible decoder.** Its README's
"Differences from xtool 0.9.9" explicitly says the programs do not read each
other's containers. The actual decode dispatch in `ytool.dpr:999-1075` accepts
`YTOOL_PRECOMP`/`YTOOL_PRECOMP2` for precompression data, defined as `XTP1`/`XTP2`
in `precompressor/PrecompMain.pas:21-42`. The old `XTL0` constant is retained but
is not an accepted precomp decode case. Other cases dispatch to I/O and execute
containers; unknown magic raises an exception. Changing only the magic would
not establish record-layout, codec-option or patch-format compatibility.

No native binary was built: the task conditioned building on compatibility,
and this source fails that prerequisite. `command -v fpc ppcx64 git` found only
`/usr/bin/git`; neither FPC command was available. No portable compiler was
downloaded and no native roundtrip or game decode was run for ytool.

Pinned source references:

- https://github.com/YadeWira/ytool/tree/de169fc9680f67ad91418709e257af816a2b46b9
- https://github.com/YadeWira/ytool/blob/de169fc9680f67ad91418709e257af816a2b46b9/README.md
- https://github.com/YadeWira/ytool/blob/de169fc9680f67ad91418709e257af816a2b46b9/ytool.dpr#L990-L1075
- https://github.com/YadeWira/ytool/blob/de169fc9680f67ad91418709e257af816a2b46b9/precompressor/PrecompMain.pas#L21-L42

## Recovered helper identities: static observations only

All four recovered `xtool.exe` files are AMD64 PE images, 3679232 bytes, with
identical SHA-256:

`de09c5df6a732ad1a8060874c722fd0ef694e8be61acb1d12630a0d6e58e1531`

The first image contains the UTF-16 banner **`Version 0.9.2`**, alongside
`XTool is created by Razor12911` and its decode help. Its PE version resource
is `0.0.0.0`, so that resource is not a useful product-version identifier.
It also embeds zstd 1.5.7-related text; that does not identify the external DLL
selected by an mkw directory.

The four `libzstd.dll` files are also AMD64 PE images. Versions below were
confirmed without execution: parse the export directory, locate
`ZSTD_versionNumber`, and read its `mov eax, immediate; ret` instructions. The
embedded printable version strings agree.

| Directory | DLL version | Export RVA | Static return | DLL SHA-256 |
|---|---|---|---|---|
| mkw1 | 1.4.5 | `0x3a10` | 10405 | `9f99871d03dba3b57b7837ec0943b8daab25cd4ce90848866476a9e2714d3a1c` |
| mkw2 | 1.4.0 | `0x39f0` | 10400 | `7b4d50b3fa84b046ea8a132c88307f0dd62befa4a73b4ef460249899ac3645f0` |
| mkw3 | 1.3.4 | `0x3940` | 10304 | `9bef1e2c8eee89d9f54713f01808aacb195bbded5991e11f80b88d132b60f5e4` |
| mkw4 | 1.3.7 | `0x39e0` | 10307 | `f0f830ac40086d63d6133056054471dc757ca0841ad64a59e1c32a3c0c95104d` |

Therefore the supplied inverse-stage directory order
`mkw1 -> mkw4 -> mkw2 -> mkw3 -> mkw2` corresponds to codec versions
**1.4.5 -> 1.3.7 -> 1.4.0 -> 1.3.4 -> 1.4.0**.
The configured original-helper command remains `decode -t100p - -`; it was
not executed during this investigation.

Only 64 bytes of the running `native/work/fg01-srep.bin` were read. They begin
`17 18 35 26 53 52 45 50 03 01 00 00 ...` (SREP magic/version 3), not an exposed
xtool container. The post-SREP xtool header was not independently inspected.
The running file and process were not modified or interrupted.

## Ytool CLI, library selection and build dependencies

The following are source-supported commands for **ytool's own containers**, not
commands verified against the repack:

```text
ytool --version
ytool decode -t100p input.ytp output
ytool decode -t100p -zstd/absolute/path/to/libzstd.so input.ytp output
```

`ytool.dpr:751-759` implements the version switch. Decode's `-t` option is parsed
at `PrecompMain.pas:1364-1366`. `imports/ZSTDDLL.pas:347-382` collects concatenated
`-zstd<path>` candidates and loads the first one that resolves the required
compress/decompress functions. It selects one library, not multiple simultaneous
versions. If no candidate loads, it falls back to built-in zstd 1.6.0; a failed
override must therefore not be mistaken for successful version selection.

On Linux, `common/LibImport.pas:65-76` uses `dynlibs.LoadLibrary` for native
libraries. Its in-memory path also calls that native loader through a memfd or
temporary file. This does not implement PE DLL loading or Windows ABI adapters;
passing the recovered DLL as `-zstd...` does not make it usable on Linux.

The README requests FPC 3.2.2, gcc/g++, git, cmake and 7z. The native build is more
than a Pascal-only executable: `contrib/build-native-linux.sh` builds pinned C
objects for zstd 1.5.2 (internal), zstd 1.6.0 (the zstd codec), multiple lz4 versions,
xxHash, LZMA SDK, zlib, libdeflate, lzlib, fast-lzma2, FLAC, WavPack and PJA.
Optional plugin construction is separate. The upstream README contains the
complete FPC unit/object search paths. These scripts were read, not executed.

Ytool's own code is MIT, copyright 2016-2023 Razor12911 and 2026 Yade E. Bravo;
upstream `LICENSE` and `THIRD_PARTY.md` remain intact. This does not relicense
bundled third-party units. In particular, its third-party inventory reports
separate mORMot terms and no declared licence for several Delphi codec bindings.

## ABI handoff for the original-helper route

The recovered Windows-x64 zstd exports use the Microsoft x64 calling convention.
Linux native codec exports use the native SysV convention. The needed adapter
direction depends on which code is retained:

- Linux host -> recovered PE DLL: a SysV-facing wrapper calls a function pointer
  declared `__attribute__((ms_abi))` for the DLL export.
- Recovered xtool -> native Linux codec: an `ms_abi` entry shim forwards to the
  native codec's ordinary function, rather than putting its raw address into
  a Windows call target.

Signatures must cover stack arguments, 32-bit parameter/enumeration fields,
64-bit `size_t`, return values and any allocator callbacks. Structure returns
also require a typed adapter; matching the bytes of a record is not sufficient.
For example the ytool binding describes `ZSTD_compressionParameters` as seven
32-bit fields and `ZSTD_getCParams` returns that record. This binding is a useful
signature reference, not evidence that the original helper reaches that call.

The original EXE contains these relevant dynamic-symbol strings (observed names,
not a proven reachable-call inventory):

```text
ZSTD_CCtx_refPrefix ZSTD_CCtx_reset ZSTD_CCtx_setParameter ZSTD_DCtx_refPrefix
ZSTD_compress ZSTD_compress2 ZSTD_compressBound ZSTD_compressCCtx
ZSTD_compressStream ZSTD_compress_generic ZSTD_compress_usingCDict
ZSTD_createCCtx ZSTD_createCDict ZSTD_createDCtx ZSTD_createDDict
ZSTD_decompress ZSTD_decompressDCtx ZSTD_decompress_usingDDict
ZSTD_endStream ZSTD_findDecompressedSize ZSTD_findFrameCompressedSize
ZSTD_flushStream ZSTD_freeCCtx ZSTD_freeCDict ZSTD_freeDCtx ZSTD_freeDDict
ZSTD_getCParams ZSTD_initCStream
```

The 1.3.4/1.3.7 DLLs export `ZSTD_compress_generic`, while 1.4.0/1.4.5 export
`ZSTD_compressStream2`; the older name is absent from those two newer inspected
export tables. Do not replace version-specific lookup with one unconditional
symbol. Ytool's own `ZSTDRestore` at `PrecompZSTD.pas:966-1055` reconstructs zstd
streams by recompression, including a streaming path choosing between these
APIs. It illustrates why ordinary decompression compatibility alone does not
prove byte-exact precompressor restoration; it is not proof of xtool 0.9.2's
exact restore algorithm.

No PE guest entry point, Wine code, codec export or Linux ytool binary was
executed. No claim of compatibility with the recovered Windows DLLs or the
repack's xtool framing is made.
