# Persistent, version-specific zstd PE export worker

`native/zstd_bridge.cpp` maps a caller-pinned recovered DLL with `PeImage` and
calls exports directly through Microsoft-x64 function pointers. No DLL entry,
CRT startup or TLS callback is run. Linux libc imports use explicit MS-ABI
adapters; there are no Wine dependencies. This executes unrestricted machine
code in an RWX prototype mapping, not a sandbox. The caller must hash-pin the DLL
before launch and impose its process/output limits.

## Build and protocol

```sh
g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic -maccumulate-outgoing-args \
  native/zstd_bridge.cpp -o native/zstd_bridge
native/zstd_bridge /tmp/opencode/mkw-codecs/mkw1/libzstd.dll < requests > frames
```

Requests are sequential, little-endian:

```text
uint32 old_size
uint32 new_size
uint32 option
byte[new_size] transformed_data
```

Each successful request emits exactly `old_size` bytes to stdout, with no response
header. Requests reuse one compression context until clean stdin EOF. Diagnostics
go exclusively to stderr. Exit2 means load/protocol/compression/size failure;
already completed responses may remain on stdout. Partial requests are errors.

Supported options are variant0, nonstreaming, no patch/extension, no reserved
high bits: allowed mask `0x3ff8`. Bits3..7 give level magnitude, bit8 negates it,
bits9..13 set numeric context parameter101. Option80 means level10, sign0,
parameter101=0. NewSize is limited to64 MiB; both sizes must be positive and
OldSize<=NewSize. The destination capacity is NewSize, matching xtool.

## Exact algorithm evidence

Retained snapshot `/tmp/opencode/mkw-xtool.snapshot.json`, evidence
`ev_b8b1ea976b825547aa13971ad892b5a63165040984ff207e9478871e2e929d7c`,
contains restore `0x6b34d0` and bit extractor `0x6570f0`. For option80:

1. Lazily create/reuse a per-worker context through cell`0x75e7e0`.
2. Set context parameter100=10 and parameter101=0 when the setter exists.
3. Prefer cell`0x75dbf8`. Its target variable is`0x788d70`.
4. Otherwise use cell`0x75ddc0`, variable`0x788d78`, with `(data,size,pos)`
   output/input buffers and end directive2.
5. Only if both are missing, original code falls back through cell`0x75dd78`.
6. Require produced size==OldSize and emit that many bytes.

Read-only disassembly of the EXE library loader confirms exported-name binding:
`0x67ffd5` references ASCII `ZSTD_compress2` at`0x680306`; lookup result is stored
into`0x788d70` at`0x67ffe1`. Likewise `0x67ffef` references
`ZSTD_compress_generic` at`0x680315`, stored into`0x788d78` at`0x67fffb`.

Consequently the worker uses **compress2 for1.4.5/1.4.0** and
**compress_generic for1.3.7/1.3.4**, not compressCCtx merely because all DLLs
export it. All four also export the parameter setter. The worker deliberately
rejects DLLs missing both advanced exports rather than adding an untested fallback.
For generic, it additionally checks that the end operation completed and consumed
all input. Original restore checks resulting size but ignores the return status.

This nonstreaming branch does not explicitly override contentSizeFlag or
checksumFlag, nor call getCParams/compress_advanced. It uses the selected DLL's
create-context defaults, then only the two parameter assignments above. No new
guess about frame parameters is introduced. Modern Context7 documentation
corroborates that compressCCtx resets advanced parameters, but its served version
was1.5.7, not the pinned binaries; the actual EXE binding/call evidence determines
this implementation.

## Recovered DLL identity and mapper prerequisite

All four are AMD64 PE32+, preferred base **0x626c0000**, with nonempty relocation
and TLS directories. Per-process separation is needed when switching versions.

| Directory | Version | Image size | SHA-256 |
|---|---|---|---|
| mkw1 | 1.4.5 | 0xf9000 | `9f99871d03dba3b57b7837ec0943b8daab25cd4ce90848866476a9e2714d3a1c` |
| mkw2 | 1.4.0 | 0xe6000 | `7b4d50b3fa84b046ea8a132c88307f0dd62befa4a73b4ef460249899ac3645f0` |
| mkw3 | 1.3.4 | 0xcc000 | `9bef1e2c8eee89d9f54713f01808aacb195bbded5991e11f80b88d132b60f5e4` |
| mkw4 | 1.3.7 | 0xe0000 | `f0f830ac40086d63d6133056054471dc757ca0841ad64a59e1c32a3c0c95104d` |

At the bounded test, main-owned `pe_image.hpp` still rejected a nonempty relocation
directory with `PeImage: relocations unsupported`. It must permit such images
**only when still mapped at their exact preferred base**; relocation fixups are
not required for that placement. No alternate mapping or MAP_FIXED overwrite is
appropriate. This header was not edited here. Runtime TLS/global initialization
requirements remain untested until that load gate is removed.

The worker's separate mapped export reader bounds-checks the directory, function,
name and ordinal tables, string termination, ordinal indices and target RVAs.
Forwarded/null functions are rejected. Named imports handled are msvcrt.dll
malloc/calloc/realloc/free/memcpy/memmove/memset/memcmp, each through an MS-ABI
adapter into Linux libc. All other imports retain PeImage's named abort traps.
Static import tables include Kernel32/CRT/User32 functions unrelated to normal
compression; none is falsely acknowledged as successful.

## Bounded actual-descriptor test and rerun

Main-owned scanner located the first nonempty block at index210:

- Transformed payload offset: **17,616,092,270** in completed
  `native/work/fg01-xtool1.bin`.
- Block packed bytes:39,129,612.
- First descriptor `(flags,OldSize,NewSize,Auxiliary,Codec,Option)`:
  **`(0,12177,65536,1330334207,10,80)`**.
- Read only its first65,536 transformed bytes; no whole-layer decoding.

Compilation succeeded without diagnostics. The actual two-request subprocess
test exited2 before DLL execution at the mapper's relocation check, with zero
stdout bytes. Thus matching12177-byte output/frame magic/persistent reuse are
**not yet verified**. Once the main-owned mapper permits exact-base placement,
this bounded rerun checks both requests without retaining output:

```sh
python3 - <<'PY'
import hashlib, resource, struct, subprocess
from pathlib import Path
dll = Path('/tmp/opencode/mkw-codecs/mkw1/libzstd.dll')
assert hashlib.sha256(dll.read_bytes()).hexdigest() == (
    '9f99871d03dba3b57b7837ec0943b8daab25cd4ce90848866476a9e2714d3a1c')
with Path('native/work/fg01-xtool1.bin').open('rb') as f:
    f.seek(17616092270)
    data = f.read(65536)
assert len(data) == 65536
request = struct.pack('<III', 12177, 65536, 80) + data
def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
r = subprocess.run(['native/zstd_bridge', str(dll)], input=request * 2,
                   capture_output=True, timeout=20, preexec_fn=limits)
print(r.stderr.decode(), end='')
assert r.returncode == 0, r.returncode
assert len(r.stdout) == 24354
assert r.stdout[:12177] == r.stdout[12177:]
assert r.stdout[:4] == bytes.fromhex('28b52ffd')
print('PASS two frames, exact size, frame magic, persistent context')
PY
```

Even a matching size and frame magic would not prove byte equality to the
original frames: downstream layer parsing and final archive CRCs remain the
main pipeline's authoritative integration checks. No licence grant is asserted
for recovered executable bytes.
