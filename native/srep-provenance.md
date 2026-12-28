# Native SREP build

## Source and rights

- Repository: https://github.com/Intensity/srep
- Pinned Git commit: `df01e5bd599eaaa1342e0adef30a739e70fbdfad`
- Git tree: `f6f2f65f8b52fc2df9113e4082656e1dd817ec5b`
- Checkout: `native/srep-source` (detached HEAD; upstream files unmodified).
- Source identifies itself as **SREP 3.93a beta**, October 11, 2014.
- `Compression/SREP/srep.cpp` SHA-256:
  `66e7c99db46edf8bb1f378e8363ddc01e0987ed42317f22d126a86482d171668`
- `Compression/SREP/decompress.cpp` SHA-256:
  `2443cc033401102c484ae7753dac82513fa9f24415e9a4b070359728b1351345`
- Upstream `Makefile` SHA-256:
  `14910dec77a9358c2ec9f978e54cd36688472daaa62ed7d9a4dab397a1d8bbe8`

Original comments and rights notices are retained. SREP source headers state
"Copyright (C) 2009-2014 Bulat Ziganshin. All rights reserved." and give
`Bulat.Ziganshin@gmail.com` for questions or buying a commercial source licence.
No general reuse or redistribution licence is asserted here. Bundled support
code retains its own notices.

## Build

Run from the project root:

```sh
TMPDIR="$PWD/native/srep-source" make -C native/srep-source bin/srep VERBOSITY=
```

This uses the upstream Linux Makefile and existing `g++`, with static linking;
it does not run the installation target. Compiler temporary files stay in the
project checkout. The resulting executable is:

`/home/reujdon/Downloads/fitunpack/native/srep-source/bin/srep`

The observed build is a statically linked Linux x86-64 ELF executable with debug
information, SHA-256:
`3725f33a5bd06091dda9cad3ed673e4fea439e7b47672318c18b4205bccf72eb`.
Rebuilds may differ due to toolchain, build paths and debug information.

Build succeeded without source fixes. Diagnostics: a bundled SipHash
`always_inline` warning and the linker warning about upstream `tempnam` use.

## Decompression

Use explicit `-d`; do not pass the FreeArc method label `srep:m3yf` as a CLI flag.
The decoder reads its method from the SREP stream header.

File input and file output (including format 4):

```sh
native/srep-source/bin/srep -d input.srep output.bin
```

Stdin and stdout, tested for formats 1, 2 and 3:

```sh
native/srep-source/bin/srep -d \
  -temp="$PWD/native/srep-source/decode-history.tmp" - - \
  < input.srep > output.bin
```

Use an unused project-local history filename for each invocation: upstream opens
it for writing and may delete it during cleanup. Run with a project-local working
directory so any other upstream scratch files also remain project-local. Decoder
status goes to stderr. Check the exit status before using output.

Format 4 needs seekable input to locate its footer: redirecting its bytes into
stdin failed with `Not found SREP compressed file footer in file -`. Keep that
format in a regular input file. The history option does not make stdin seekable.

## Verification performed

- Upstream `tests/roundtrip.py`: all eight checks passed, covering empty and mixed
  generated input with `-m3o`, `-m5o`, `-m3f` and `-m3` (formats 1 through 4).
  Tests verify stream version and byte-exact file output.
- Additional real-pipe stdin/stdout checks: formats 1, 2 and 3 passed with
  884736 decoded bytes each, output SHA-256
  `95e5db3afe86305820e6d638095e81c2382c69cc50c97ed67a12e055ae866105`.
  Input was `bytes(range(256)) * 512 + b'native-srep-pipe-check\n' * 32768`.
- Format 4 pipe input failed as described above; its upstream file roundtrip
  passed. No source fix was attempted for this input-seeking requirement.
- Test temporary directories were created inside `native/srep-source` and
  automatically removed.

Actual repack SREP input has not yet been tested. Matching the helper version
does not establish the FreeArc/CLS framing or the meaning of its `y` method
modifier. This upstream decoder is not a sandbox; no malformed-input audit was
performed. Only native Linux SREP code was built and executed.
