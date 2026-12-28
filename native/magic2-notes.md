# Bounded native magic2 bridge

## Scope and identity

`magic2.cpp` calls the internal LOLZ decoder directly in a disposable Linux
x86-64 process. It reuses the existing `pe_image.hpp` fixed-base mapper and
Microsoft-x64 ABI adapters. It does not run the EXE entry point, static CRT
startup, TLS callbacks or CLS IPC, and has no Wine dependency.

This is a pinned-image RWX research prototype, **not a sandbox or a general
Windows runtime**. No rights to redistribute the supplied proprietary helper
are asserted. The helper itself is not copied into the project.

Required input image:

- `/tmp/opencode/mkw-installer/tmp/cls-magic2_x64.exe`
- SHA-256: `d92f7c60256509f74e36d9b5aab041fe44999b1a3910d70aa83c9d01f062ea29`
- PE64 preferred base: `0x140000000`
- Internal decoder RVA: `0x13da0`; signature `DWORD __attribute__((ms_abi))(void*)`
- Static banner: LOLZ v22c4b, Dec 30 2018.

The C++ CLI deliberately relies on its launcher to pin that SHA-256;
`magic2-probe.py` verifies it before launching. Do not use other images with this
entry point or context layout.

## Build and CLI

From the project root, using the installed Linux compiler:

```sh
TMPDIR="$PWD/native" g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic \
  -maccumulate-outgoing-args -pthread native/magic2.cpp -o native/magic2
```

No installation target or system changes are required.

```text
native/magic2 IMAGE INPUT OFFSET PACKED_LENGTH OUTPUT [OUTPUT_LIMIT WALL_SECONDS]
```

`OFFSET` and `PACKED_LENGTH` are unsigned decimal byte counts. The input must be
a regular file and the entire bounded range must exist. Reads use `pread` within
that range; the archive is not copied. OUTPUT is opened with `O_EXCL`, mode0600;
an existing path is never overwritten. Failure or a probe cap can leave a partial
output, which must not be treated as a successfully decoded archive.

Called with eight arguments, the limit is CPU time, so a pause does not consume it,
and the worker ends with its parent. Standalone defaults are a 30-second wall-clock alarm and a 64 MiB output ceiling. The main
pipeline added explicit optional output-byte/wall-second overrides; the 2 GiB
aggregate Heap/VirtualAlloc allocation budget remains fixed. The dedicated
Python launcher additionally sets a 4 GiB process
address-space limit, disables core dumps, limits file size to64 MiB, runs in a
temporary project-local directory, and removes its partial output afterward:

```sh
python3 native/magic2-probe.py \
  /tmp/opencode/mkw-installer/tmp/cls-magic2_x64.exe \
  '/home/reujdon/Downloads/torlink/Mario Kart World [FitGirl Switch 2 Repack]/fg-01.bin' \
  31 17778634854
```

## Guest boundary

The context is a zeroed, aligned `0x2a0`-byte buffer, with file mode1 at`+0x28c`,
input/output handles at`+0x290/+0x298`, argc0 at`+0x160`, section`magic2` at`+0x178`
and an empty INI path at`+0x188`. Reached profile queries return MaxThreadsUsage1
and MaxMemoryUsage/ldmfMaxMemoryUsage512m, otherwise the supplied default.
The codec still needs about1 GiB for the observed stream despite that memory
preference. There is no claim that this preference is a strict decoder limit.

Reached IAT callbacks cover bounded input/output, real heap/VM allocation,
recursive critical sections, unnamed manual/auto-reset events, thread creation,
single and multiple waits, handle closure, error state, console diagnostics,
system information and memory status. Multiwait checks all states under one lock
and consumes auto-reset signals only when its wait condition is satisfied.
Thread termination remains signaled; event/thread handles are backed by shared
objects. `SetThreadPriority` explicitly returns failure with error50; priority
adjustment is unsupported. No thread or synchronization call fakes success.

Each executing guest thread gets a minimal GS-based NT_TIB-shaped record holding
its real Linux stack bounds and self pointer. This satisfies the pinned CRT
stack probe at`0x14004367c` (`mov gs:0x10,r11`). This record is not a complete
TEB/PEB, and is used only in the disposable bridge process.

Unknown imports retain the mapper's named abort trampolines. No internal CRT
allocation hooks were needed on the observed path. The static CRT's temporary
file/spill path, other profile modes, and further APIs remain unimplemented.
Unsupported allocation modes, named events, security attributes and suspended
thread creation stop explicitly, except release callbacks return documented API
failure rather than terminating the process (details below). Guest instruction execution is unrestricted;
the host-side byte and allocation limits are not security boundaries.

## Verification and observed progress

Native-only callback checks (no PE image is loaded by these tests):

```sh
TMPDIR="$PWD/native" g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic \
  -maccumulate-outgoing-args -pthread native/magic2-test.cpp -o native/magic2-test
native/magic2-test
```

Passed: event timeout/auto-reset/manual-reset, multiwait any/all and atomic signal
consumption, ABI-compatible worker execution and thread completion, recursive
critical sections, zeroed heap/reallocation, VM allocation/release, and bounded
file reads ending at the declared range. Both C++ builds passed without compiler
warnings.

`inspect_archive` reported the real fg01 data block at offset31, packed length
17778634854, method
`xt4mkw2+xt4mkw3+xt4mkw4+xt4mkw5+xt4mkw1+srep:m3yf+magic2`.
Its first9 bytes are `44 48 28 ee 1f 00 94 ff 00`.

The pinned real-input probe passed its **bounded-progress** check:

- Read9-byte header,2 bytes,4 bytes,5790 bytes,4 bytes,92403989 bytes.
- Final physical input position92409829: **92409798 payload bytes consumed**.
- Remaining bounded input17686225056 bytes.
- Produced four16 MiB chunks, **67108864 output bytes**, then exited2 at the
  intentional output cap.
- Partial output SHA-256:
  `dd97265817d8edb3e8cb35e9c26de56d68283bf6c553bb1d4b3960a1be4dcdea`.
- Last logged large-allocation aggregate1081433720 bytes (additional small
  allocations are possible).
- The Python probe removed the temporary partial output; no17.78 GB copy was
  made and no full decode was attempted.

Earlier bounded runs exposed the GS stack-probe dependency, then the actually
reached GetSystemInfo, GlobalMemoryStatusEx and WaitForMultipleObjects imports.
Those paths were implemented rather than returning dummy success. A1 GiB
allocation budget was insufficient and was raised to2 GiB for the successful
bounded probe; the external address-space limit was raised from2 to4 GiB.

This initial probe demonstrated native execution and decoded-byte production,
not independently verified full decompression. Later integration and cleanup
observations follow; spill behavior and final archive integrity remain unverified.

## Full-run cleanup failure and corrected release contract

The main pipeline's original full run (PID156767) consumed the complete packed
range: `native/work/magic2-fg01.log` ends with output34,453,288,061 bytes, physical
input position17,778,634,885 and remaining0. It then exited at the bridge's generic
`invalid allocation release` diagnostic, before logging the decoder return code.
The main pipeline reports the resulting SREP stream completely decoded to
54,303,809,029 bytes, and its outer XTL0 layer restored successfully. These are
strong downstream consistency checks, but not a successful magic2 cleanup/exit
or final archive-CRC proof.

The concrete bridge defect was that `release()` called `_Exit(2)` on an invalid
release instead of returning an API failure. The old log contains no pointer,
allocation family or guest call site. **It does not establish NULL as the failing
address, or distinguish a duplicate release from an allocation-family mismatch.**
Static inspection of the pinned image shows nonnull guards at decoder cleanup
VirtualFree call`0x140015186` and the worker's destructor`0x14003c170` (VirtualFree
calls span`0x14003c18d` through`0x14003c60d`). These call sites ignore the BOOL
result. Therefore a NULL-only shortcut is not an evidence-backed repair.
Snapshot decoder evidence:
`ev_0268e8fa9eb5eee9591df133e54d1a8a533d8231c5c24045a823af7d80248938`.

The corrected callbacks behave as follows:

- `VirtualFree(ptr,0,MEM_RELEASE)` actually unmaps and succeeds only for a tracked
  VM allocation base. NULL, interior/untracked/already-freed pointers and heap
  allocations return0; no allocation is freed or accounting changed on rejection.
- Wrong MEM_RELEASE size or invalid type returns0. MEM_DECOMMIT remains explicitly
  unimplemented and returns0/error50, without pretending to decommit anything.
- `HeapFree` preserves the documented NULL-pointer allowance. A tracked heap block
  is really freed; a VM/wrong/untracked pointer or invalid heap/flags returns0.
- Allocation accounting and registry removal occur only after a successful host
  release. A failed `munmap` leaves both unchanged and reports the host errno.
- Failures log API, reason, pointer, expected/tracked allocation family where
  available, guest caller return address, and bridge last-error code; invalid
  size/type/heap/flags diagnostics include their argument values.

Bridge-selected last errors are487 for rejected addresses/families or failed
unmap,87 for invalid parameters,6 for an invalid heap,50 for unsupported decommit.
Microsoft documents failure/last-error reporting, but does not enumerate each
invalid-pointer error for these functions; these are explicit bridge choices,
not measurements of every Windows failure case. No failed free returns success.

Contract references fetched with Context7:

- https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualfree
  — MEM_RELEASE requires the original reservation base and size0; failure returns0
  and exposes extended information via GetLastError.
- https://learn.microsoft.com/en-us/windows/win32/api/heapapi/nf-heapapi-heapfree
  — releases HeapAlloc/HeapReAlloc blocks; lpMem may be NULL; failure returns0.

Native-only tests cover NULL, duplicate and interior VM release, both wrong-family
directions, invalid heap/flags, invalid release size/type, unsupported decommit,
and successful releases after failures. Rejected operations must leave live
allocation bytes writable and registry/accounting intact, and all valid releases
must eventually leave zero tracked bytes. Existing synchronization/read tests
remain included. These tests load no PE and do not execute codec instructions.

**Full rerun required:** this corrects the callback failure contract and improves
diagnostics, but the original failed pointer cannot be recovered from the old
log. The full 34 GB decode was not repeated for this change. A later main-owned
run must confirm decoder return0, exhausted input, normal output close and inspect
any new failed-release diagnostics; downstream final CRCs remain necessary.
