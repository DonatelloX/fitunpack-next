# Local stage decoders

Automatic mode still prefers a supported built-in backend. For a method that
needs another decoder, pass an operator-owned manifest with
`--stage-decoders /path/to/decoders.json`. The default runtime is Linux. Wine
is an explicit option for comparison with an authorized Windows original.

The planner reads `tmp/arc.ini` with `innoextract`. The executable basename
declared there must match the manifest for the selected method. The method is
matched including any parameters in the archive. The program and arguments
come from the local manifest. The installer remains data throughout this
process.

## Manifest

Paths may be absolute or relative to the manifest. Use an executable that
reads one packed stage on stdin, writes its decoded bytes on stdout, and
reports diagnostics on stderr.

```json
{
  "decoders": {
    "example": {
      "program": "example.exe",
      "executable": "./example-linux",
      "sha256": "<64 lowercase hexadecimal digits from sha256sum>",
      "transformation": "COMPRESSION",
      "license": "<license of the decoder>",
      "arguments": []
    }
  }
}
```

A keyed transformation also requires `"transformation":
"CRYPTOGRAPHIC_TRANSFORMATION"` and an `authorization` entry describing
permission to use that implementation. Protected transformations are outside
the registry's scope. Keep manifests, original executables and any key material
outside the repository.

For an authorized Windows decoder, set `"runtime": "wine"` on its entry.
Wine is found on PATH or through `FITUNPACK_WINE`. For a relocatable distribution
point that variable at its `bin/wine`. The sandbox requires `bwrap` (Bubblewrap)
and Linux user namespaces. If sandbox setup fails, extraction stops at that stage.

Each Wine stage starts offline with a fresh temporary prefix. In Windows,
`W:` contains the working directory and the selected executable. `C:` contains
the temporary Wine system and the default `Z:` mapping is removed before the
decoder starts. The sandbox mounts Wine and required system paths read-only.
The host home, mounted drives, repack folder and destination are excluded.
The decoder reads and writes through stdin and stdout. It must be self-contained.
Wine runs in console mode with Explorer, desktop integration and the browser,
.NET and multimedia add-ons disabled. The installer remains data throughout.
Older manifests may still contain `wine_prefix` and Wine stages ignore it.

## Diagnosing compatibility and extraction

1. Run `fitunpack-next INPUT --stage-decoders DECODERS.json --check-compatibility`.
   Inspect the first blocked method. A mismatched declaration usually means
   the alias, method parameters, or decoder basename differ from the manifest.
   A SHA-256 mismatch means the configured executable needs review.
2. `DECODER_VALIDATION_PENDING` means the planner can attempt the stage.
   The rest of the archive's stages must also be available on the same backend.
   A successful compatibility check does not exercise the decoder.
3. Extract with the same manifest. A decoder error points to `decoder.log`
   in the archive's work directory. Check binary architecture, arguments,
   stage ordering and whether stdout contains only decoded bytes. If decoder
   inputs change, stage checkpoints from the previous decoder configuration are
   discarded. Completed CRC-verified archives remain reusable.
4. Record archive checksum verification, extracted-file CRCs and final
   installer MD5 separately. A new Rust implementation should match the
   authorized reference decoder on fixtures and pass all three available
   integrity checks on a real archive before being added as a built-in.

For the legacy XTool and KTSR blockers, see the [Pokopia case](../pokopia-case.md).

For an oo2rec v7 stage saved after the outer decoders have finished, run
`python -m fitunpack.oo2rec /path/to/block-stage.bin`. It counts the leading
literal blocks and reports the offset and header of the first block with
recompression records. To restore a stage on Linux x86-64, use
`--restore OUTPUT --method doodle9ma --oodle /path/to/oo2core_7_win64.dll`.
Use `doodle9ka` for the Kraken stage. The worker accepts the pinned Oodle 7
library supplied by the installer and runs its compression entry point.
Keep the checkpoint and compare the restored bytes with a reference before
using this path as evidence for automatic extraction.
