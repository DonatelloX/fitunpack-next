# Exact recovered xtool: direct-call boundary and XTL0 framing

## Target and mapper

Target: `/tmp/opencode/mkw-codecs/mkw1/xtool.exe`, SHA-256
`de09c5df6a732ad1a8060874c722fd0ef694e8be61acb1d12630a0d6e58e1531`.
The following addresses apply only to this image, whose banner is version0.9.2.

Read-only PE inspection confirmed AMD64, optional magic0x20b, preferred base
`0x400000`, entry RVA`0x3112a0`, and base-relocation directory `(RVA=0,size=0)`.
**No change to the mapper's relocation rejection is required for this EXE.**
No guest instructions, EXE entry point or decoder were executed in this task.
No input from the actively written fg01 file was decoded.

## Actual decoder, not the string-reference candidates

Assembly in the CLI decode branch gives this sequence:

1. `0x7126e4`: construct buffered input through `0x65a2b0`.
2. `0x712705`: `0x4f5290(input, &magic, 4)` consumes the magic.
3. `0x712710-0x712733`: dispatch `XTL0` (`0x304c5458`), `XTL1`, `XTL2`.
4. XTL0: `0x71276c` constructs output, then `0x712796` calls options parser
   `0x6e02c0(argument_array, &options)`.
5. `0x71279b-0x7127b0`: call `0x6f7e80(input, output, &options)`.

The proposed machine-code call signature is therefore:

```cpp
using Decode = void (__attribute__((ms_abi)) *)(
    void* input_stream, void* output_stream, void* decode_options);
// image.address(0x2f7e80); input position must already be 4, past XTL0.
```

`0x6dc670` and `0x6d6570` are unit/codec-registration initializers, **not decode
entry points**. Their Decode strings are INI keys. Both decrement unit counters,
build configuration/registration state and install callbacks in global records.

## Confirmed options layout

Embedded RTTI at`0x6dd790` names **TDecodeOptions**, size`0x28`, and all six fields.
Decompiler reads/writes independently confirm the used offsets:

| Offset | Type | RTTI field name / observed behavior |
|---|---|---|
| 0x00 | 8-byte managed UnicodeString pointer | Method; replaced from container header |
| 0x08 | int32 | Threads; at least1 when parsed normally |
| 0x0c | int32 | Depth; read as a four-byte container field |
| 0x10 | int64 | DedupSysMem |
| 0x18 | int32 | DThreads |
| 0x1c | padding | alignment |
| 0x20 | int64 | DMem |

This is **not** a pointer to a NUL-terminated C method string: decoder entry
copies the record and invokes managed-record addref/finalization routines
`0x4154c0` and `0x414c10`. A zero method is an empty Delphi string, but that alone
does not initialize the Delphi runtime or establish a safe direct call.

## Stream object ABI

`0x4f5290` is exact ReadBuffer. It calls:

```text
int64 __attribute__((ms_abi)) read(Self, void* buffer, int64 count)
    through [*[Self] + 0x40]
```

It loops short reads. A negative first result or a later nonpositive result
invokes error virtual slot`+0x00`; returning zero at unexpected EOF is not enough
to escape the original loop unless that error path actually raises/stops.

`0x4f5300` is the corresponding exact WriteBuffer, virtual slot`+0x48`, error
slot`+0x08`. The original code also reaches stream size/position/set-size helpers
and object construction/destruction. The two read/write slots are **not** a
complete verified fake TStream VMT.

`0x65a2b0(Class, construct_flag, underlying_stream, input_flag, capacity)` is a
buffered-stream constructor, not an ordinary handle wrapper. It writes:

| Object offset | Meaning |
|---|---|
| 0x10 | input flag byte |
| 0x18 | allocated buffer pointer |
| 0x20 | int32 capacity |
| 0x24 | int32 initially0 |
| 0x28 | int32 initial available count |
| 0x30 | underlying stream object |

For input it immediately prefetches using the underlying stream's virtual
slot`+0x30`. CLI class pointer comes from`[0x651820]`; capacity is`0x3ffef2`.
There is no evidence that passing an fd or a FILE pointer here is valid.

## Initialization blocker for a direct-call executable

`0x6f7e80` builds a dynamic codec registry at`0x789e20` by copying15 records,
each`0x58` bytes, through pointer slots`0x75e268,0x75e260,...,0x75e1f8`.
These refer to initially zero-filled global storage:

```text
7897a0 7898e8 789a50 789b20 789bd8 789cb0 789338 789398
789448 7894d8 789560 7895f0 789670 789720 788ea0
```

The loader does not execute the unit initializers that populate them. The main
decoder also immediately performs Delphi allocation/reference-counting, creates
thread/synchronization objects, installs timing state, and invokes
`0x6f3b80(input, output, options)`. That setup allocates per-thread/per-depth
objects and calls `0x6e5c10(threads, method)` to match codec names/options against
the populated registry and invoke each codec's init callback at record`+0x20`.
The decode restore callback is later selected at record`+0x50`.

The callback/helper table passed to codecs is `[0x75dc30] = 0x788ef8`.
Its populated state, the relevant codec-unit initializer closure, Delphi memory
manager/TLS/exception state, and a full host stream VMT were **not established**.
Calling either string-reference initializer and then Decode is therefore not a
proven initialization sequence. No guessed direct-call prototype was run.

## XTL0 outer serialization: exact read order

`0x6f3b80` reads the following **after the CLI has consumed four-byte XTL0 magic**.
All multibyte integers are little-endian:

```text
int32 depth
uint8 method_byte_length
byte[method_byte_length] method
int32 resource_count
repeat resource_count:
    uint8 name_byte_length
    byte[name_byte_length] name
    int32 resource_size
    byte[resource_size] resource_data
int32 dedup_mode                       # global 0x75b42c
```

Resource bytes are added to the resource table through`[0x75de88]`. The exact
byte-to-managed-text conversion is not treated as an arbitrary UTF-16 string;
the inspector preserves the original bytes and supplies an escaped ASCII view.

`0x6f7e80` then reads a one-byte transport selector:

| Byte | Behavior |
|---|---|
| 0 | pass original input stream directly |
| 1 | construct stream at`0x681db0`, class`0x681660`; set its`+0x10` from DThreads |
| 2 | construct external-command stream through`0x65a710`, using global`0x75b438` |

The codec implemented by transport1 has not been established; it is not guessed.
The block engine is `0x6f4a50(payload_stream, output, 0, 0)`.

At top depth, if **dedup_mode >= -1**, the block engine first reads:

```text
int32 dedup_entry_count
repeat dedup_entry_count: int32 index, int32 auxiliary
uint64 auxiliary_value
```

For **dedup_mode >0**, it then starts an external SREP decode stream and reads
blocks from that stream, not directly from the outer input. The bounded inspector
stops there, rather than interpreting SREP bytes as block counts.

## Raw block serialization and descriptor layout

For an unwrapped payload (transport0, dedup_mode <=0), at depth0:

```text
resource_updates                       # depth0 only, format below
int32 stream_count
if stream_count <0: end
int64 block_data_size
byte[stream_count *18] descriptors
if stream_count >0: byte[block_data_size] transformed_stream_data
for each stream descriptor:
    int32 literal_length
    byte[literal_length] literal_bytes
    # reconstructed stream is emitted here
int32 final_literal_length
byte[final_literal_length] final_literal_bytes
# next resource_updates, then next stream_count follows
```

**Correction:** `0x6f4830` consumes resource updates before the initial count
and after every completed block, before the next count. My original notes and
inspector omitted this helper's input consumption. At depth0 it reads:

```text
int32 update_count
repeat update_count:
    uint8 name_length
    byte[name_length] name
    int32 data_length
    byte[data_length] data
```

It appends these to the same table as initial header resources. At recursive
depth >0 this helper consumes nothing; the top-depth dedup prefix is also absent.
A depth0 terminator is preceded by an update batch, but has no following size or
literals. Literal lengths remain **four-byte signed integers**, not eight-byte.
`0x65bb60`/`0x65c500` implement an optional cache stream; with a null cache the
read implementation forwards directly, adding no serialization fields.

### Bounded checks on the completed first layer

Read-only metadata checks on `native/work/fg01-xtool1.bin`, size54,303,809,029:

| Offset | Field | Value |
|---|---|---|
| 22 | update_count | 0 |
| 26 | stream_count | 0 |
| 30 | eight-byte block_data_size | 0 |
| 38 | four-byte final_literal_length | 83,886,080 (80 MiB) |
| 42 | literal data | next encoded layer's XTL0 header |
| 83,886,122 | next update_count | 0 |
| 83,886,126 | next stream_count | 0 |
| 83,886,130 | next eight-byte block_data_size | 0 |

The literal was skipped with seek, not read/decoded. The repeated XTL0 headers
at42,84,... belong to encoded layers carried as ordinary literal data. They do
not select descriptor flags&2. That flag separately calls the **raw block
engine** at depth+1, without CLI magic/header/transport dispatch, then reads an
int32 main-data length and bytes, followed by int32 extension length and bytes,
from the reconstructed intermediate stream.

For main-owned `native/xtool_scan.py`: start at `first_resource_update_offset`
and consume `Reader.resources()` before **each** count, including the terminator.
`first_block_offset` now points to the actual count after the first update batch.
The scanner was not edited here.

The single-worker path copies the bulk block payload into memory and advances
the restore cursor by descriptor NewSize for ordinary entries. Multiworker
decoding reserves max(OldSize,NewSize) per stream and uses extra synchronization.
The document specifies the physical single-worker read order, not the complete
in-memory scheduling protocol.

The packed descriptor is **18 bytes**, with no checksum field:

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | uint8 | flags |
| 0x01 | int32 | original/restored size |
| 0x05 | int32 | transformed input size |
| 0x09 | int32 | codec auxiliary/resource value |
| 0x0d | uint8 | codec registry index |
| 0x0e | uint32 | codec option; duplicate-table index when flags&4 |

`0x6f3460` demonstrates the flag meanings:

- `flags&1`: final four bytes of transformed data hold an extension size;
  subtract that size plus4 from the transformed size, and pass the extension
  pointer separately to the codec restore callback.
- `flags&2`: recursively decode a nested precompression payload before restore.
- `flags&4`: copy through the dedup data manager using the option value instead
  of invoking the normal codec restore callback.

For ordinary entries the callback has seven Microsoft-x64 arguments:
`(worker, depth, data, extension, &stream_info, output_callback, helper_table)`.
The passed stream_info contains old/new/extension sizes, auxiliary and option
values. Additional resource/patch/codec semantics need tracing before a native
restorer can claim compatibility.

## Zstd restore entry and option encoding

Static UTF-16 name `zstd` at`0x6b1638` is referenced through the sole-element name
array at`0x758630`, pointer cell`0x758618`; adjacent metadata names PrecompZSTD.
Unit initializer`0x6b3e30` fills record`0x789560`: init`+0x20=0x6b16d0`,
option parser`+0x30=0x6b2180`, restore`+0x50=0x6b34d0` (RVA`0x2b34d0`).
In the fixed15-record append order, this is **zero-based codec index10**.
The preceding unit/restore`0x6b0cf0` is LZO, not zstd.

Restore uses the seven-argument callback ABI above. Stream_info is packed20 bytes:
int32 OldSize at0, NewSize at4, ExtensionSize at8, Auxiliary at12, uint32 Option
at16. OldSize is the required reconstructed compressed size; NewSize is the
transformed main-input size. Extractor`0x6570f0(value,start,width)` implements
`(value >> start) & ((1 << width)-1)`. Parser and restore establish:

| Option bits | Restore interpretation |
|---|---|
| 0..2 | variant; only variant0 has the zstd body |
| 3..7 | compression-level magnitude |
| 8 | negate level when1 |
| 9..13 | numeric context parameter101 on the nonstreaming path |
| 14..26 | streaming input chunk size in KiB; zero means nonstreaming |
| 27..30 | not interpreted by this restore body |
| 31 | apply extension/patch after recompression |

`0x6b34d0` allocates NewSize output bytes through helper_table[0], lazily creates
and retains a context per worker in`0x7895c8`, and **recompresses** main input:

- Nonstreaming: when available, sets numeric parameters100 (signed level) and
  101 (bits9..13). Prefers function-pointer cell`0x75dbf8`; otherwise cell
  `0x75ddc0` with three-qword output/input buffer records and end directive2;
  otherwise cell`0x75dd78` with an explicit signed-level argument.
- Streaming: initializes with signed level through cell`0x75dab8`, feeds
  `((Option >>14)&0x1fff)*1024`-byte chunks through`0x75e188`, flushes through
  `0x75de68`, ends through`0x75e0c0`. Buffers are `(data,size,pos)` qword triples.
- Without bit31, produced size must equal OldSize; output_callback emits exactly
  OldSize bytes. With bit31 it calls
  `0x6a4190(worker, extension, ExtensionSize, recompressed, produced_size, callback)`
  and requires that function's returned size to equal OldSize.

These cells denote the EXE's function-pointer indirections, not verified
export-name bindings or a complete native shim ABI. Context creation uses cell
`0x75e7e0`. Patch internals and context reset behavior were not traced here.
No guest restore or byte-exact zstd reconstruction test was performed.

## Delivered bounded inspector and verification

`native/xtool_format.py` inspects the outer header and first raw block's
descriptors. It executes no target code, reads at most1 MiB, limits each counted
array to4096 entries, and seeks over resource data after checking file bounds.
These caps are inspector limits, not asserted format limits. It stops explicitly
at payload wrappers or external SREP rather than pretending to decode them.

```sh
python3 native/xtool_format.py --self-test
# Once the main pipeline has a completed post-SREP layer:
python3 native/xtool_format.py COMPLETE_XTOOL_LAYER
```

Synthetic tests cover layout, initial and block resource skipping, descriptor
extraction, truncation/bad magic, wrapped-payload stopping, and the observed
empty-block offsets22/26/38. Actual-file bounded metadata checks above confirm
the first literal and next block boundary. No codec interoperability test has
been performed. This is a format-inspection tool,
not a decoder or a replacement for the version-specific zstd restoration path.

## Retained evidence

Exclusive DLL-independent EXE snapshot was updated at
`/tmp/opencode/mkw-xtool.snapshot.json`, preserving the supplied trace.
Ghidra12.1.4 was used with the supplied JDK25 via a process-local REA invocation;
the global MCP server's incompatible Ghidra12.2/JDK21 configuration was not
changed. Every provider session was closed and the snapshot saved normally.

- Original trace: `ev_6f86b676a2edc728b134547a15620c74819e9d2054a77eda6a5676303262af92`
- Initializer candidates: `ev_0500168e4c52fbac6564134a2f5de66eba41952e774d7928d07a2893f60b781c`
- Decode/options/buffer ctor: `ev_b8fd56901f60dff339b1e6cca9f9304a0a79ba0dd95b9936ee735b4e9ec0d56c`
- Setup/block reader/ReadBuffer: `ev_3477009f2c62bd61117447b54bbadd36e2c0c11ebb3df6db01e6cb40359e9013`
- Restore/codec init/WriteBuffer: `ev_19b963d291ea26e06e89bcc072a058ba90b6423eec7921b7c3fd27f3f50a7e38`
- Resource-update helper/cache stream: `ev_9cdbc2a978f8135ad57c7cf3adc16115a39e475d00dfd0baef142d4ee4884819`
- LZO unit (excluded as zstd): `ev_20ec33c414d29453087b1564198025bead6cc2fdd5f023e8c6ffebfec37eef73`
- Zstd restore/options/bit extraction: `ev_b8b1ea976b825547aa13971ad892b5a63165040984ff207e9478871e2e929d7c`

Assembly at the CLI call sites and embedded RTTI supplement decompiler output;
decompiled declarations alone are not treated as complete source-level types.
