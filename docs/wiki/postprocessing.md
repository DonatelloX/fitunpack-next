# Final output

## Source map

| Concern | Implementation |
| --- | --- |
| Profile selection, manifest check, Odyssey reconstruction | [postprocess.py](../../fitunpack/postprocess.py) |
| MKW folder frames and HDiffPatch | [reconstruct.py](../../fitunpack/reconstruct.py), [folder_frames.py](../../fitunpack/folder_frames.py) |
| Odyssey MAP entries, gap bytes and x2 literals | [resource_map.py](../../fitunpack/resource_map.py) |
| Lossless encoder registry and worker invocation | [recompress.py](../../fitunpack/recompress.py) |
| Deterministic Yaz0 level-1 writer | [yaz0_level1.cpp](../../fitunpack/_native/yaz0_level1.cpp) |
| Deletion of intermediates | [cleanup.py](../../fitunpack/cleanup.py) |

Two reconstruction profiles exist, each tied to one installer SHA-256: MKW and
Odyssey.

## Reported states

| State | Meaning |
| --- | --- |
| `ARCHIVE_VERIFIED` | Every selected archive matched its published checksum |
| `ARCHIVE_UNVERIFIED`, `ARCHIVE_VERIFICATION_FAILED` | Not checked, with the reason, or not matching |
| `EXTRACTION_COMPLETED` | Every decoded file matched its archive CRC. Reconstruction may still be needed |
| `POSTPROCESS_REQUIRED` | A reconstruction is needed |
| `POSTPROCESS_UNSUPPORTED` | The profile, a tool or an input is missing |
| `POSTPROCESS_COMPLETED` | The reconstructed output was published |
| `FINAL_OUTPUT_VERIFIED` | Every entry of the installer manifest matched |
| `FINAL_OUTPUT_INCOMPLETE`, `FINAL_OUTPUT_CORRUPTED` | Missing files, different checksums |
| `FINAL_OUTPUT_UNVERIFIED` | The final check could not be completed |

`--verify-final` reads the final tree and the manifest. `--postprocess-only` starts
from data that is already extracted. Results are staged and verified before
publication. The manifest supplies expected paths and digests; it is never a list of
commands.

## Cleanup

Intermediates stay unless `--cleanup` is given. `--cleanup-dry-run` lists them.

- `finish_postprocessing` returns the manifest only when every entry matched in that
  run, and `plan_cleanup` requires it.
- Selection is an allowlist: resume folders of the selected archives, scratch of
  interrupted runs, installer helpers, the Yaz0 cache, and the files returned by
  `reconstruction_inputs` that match the archive path and size.
- Manifest entries, symlinks, replaced files and unknown folders are kept and listed.
  A resume folder stays if any of its files has no published copy, at
  `OUTPUT_LAYOUTS` paths where one applies ([layout](runtime.md#installer-path-layout)).
- `cleanup.json` is written first. A later run checks the final output before it
  decides to extract again.

## MKW

The patch needs Zstandard 1.4.0 for its two folder frames. That worker is separate
from the system zstd and reports its linked version. Patch scratch stays on the
filesystem of the output.

The real recovery passed HDiffPatch with every checksum enabled, published the
23.37 GB package and passed all 39 installer MD5 checks. To repeat only this phase, run
`--postprocess-only` on the verified output. See the
[worker build](../release.md#worker-zstandard-esatto-per-mkw).

## Odyssey

- The MAP gives absolute offsets and can place the same source several times. The SML
  supplies the gaps. The x2 records correct single bytes of the Yaz0 headers.
- Yaz0 compresses the original serialized SARC bytes, with a bounded window and
  deterministic matching.
- The output takes its final name only when length and installer MD5 agree. NCA data
  stays opaque and no encryption keys are processed.

Conforming Yaz0 encoders can produce different bytes for the same SARC. Read the
[sizes, benchmark and license analysis](../odyssey-postprocess.md#ricompressione-lossless)
before replacing the encoder.

## Archive CRCs pass, but an NCA is missing

The Mario Kart 8 Deluxe sample produces CRC-verified `.nca.map` and
`.nca.sml` intermediates. Its Inno installer contains the destination
`.nca.map` and a VCDIFF patch called `.nca.sml.x`. The archive also contains
`work/work/fitgirl01.txt`. This recipe specifies which SML stream to patch and
the Yaz0 compression level for each FGU. This is a separate step from FreeArc
extraction. Keep the verified intermediates.

The VCDIFF resource handler reads recognized declarations from the recipe,
extracts the destination map and patch with `innoextract`, applies the patch
with Linux `xdelta3`, encodes the resources with the native Yaz0 worker, and
assembles the file at the mapped offsets. It publishes only a file that matches
the installer MD5. It selects the layout from archive paths and checks the
recipe against the missing file in the installer manifest. It does not execute
the original batch commands or Windows programs.

On the Mario Kart 8 Deluxe sample, the patch produced 3,517,225,475 bytes
of gap data. The native worker recompressed 1,157 distinct resources for
1,158 map entries. The 7,313,690,624-byte
`450a70dabf2a93d9486661a0ed383da9.nca` matched the installer MD5
`c7c14057423baad7a34099126995eab2`.

Use `--postprocess-only` on an existing extracted output. Dependencies are
`innoextract`, `xdelta3` (or `FITUNPACK_XDELTA3`) and the native C++ worker.
A VCDIFF failure calls for checking the archived base SML and the installer
patch. For a final MD5 mismatch, compare the Yaz0 token stream, padding and
header bytes with a known-good reference before declaring support for a new variant.

## Export the verified NCA files as NSP

An NSP is a PFS0 container. The export stores the selected NCAs unchanged,
including the content metadata NCA. Pass `--export-nsp` to append the export to
a normal extraction. Add `--postprocess-only` to reuse an existing extraction.
For this layout the registered contents are in
`user/nand/user/Contents/registered`.

```bash
fitunpack-next INPUT -o OUTPUT --export-nsp \
  --export-source user/nand/user/Contents/registered
fitunpack-next INPUT -o OUTPUT --postprocess-only --export-nsp \
  --export-source user/nand/user/Contents/registered
```

The installer MD5 check precedes the export. The PFS0 writer then checks the
container structure and rereads the payloads before publishing the NSP.
See [NSP export options and verification](../pfs0-tool.md#uso-da-fitunpack-next).

The Mario Kart 8 Deluxe export produced a 7,315,216,088-byte NSP containing
three NCAs, including the content metadata NCA. The installer check passed all
258 MD5 entries, followed by `STRUCTURAL_INTEGRITY_VERIFIED` and
`PAYLOAD_INTEGRITY_VERIFIED` for the NSP. These checks cover container
structure and equality with the source payloads.


## World of Goo 2 resource patch

The pinned farc decodes `mpzz` as OGGRE. The Linux ZSTDrec stage
recompresses the saved frames at the levels in the stream. It needs
[Zstandard 1.5.2](../tools.md#zstdrec). Both stages passed the real FreeArc
file CRC checks.

The output of ZSTDrec is the CRC-checked precursor of `game/res.goo`.
The recipe applies `res.goo.x2d.x` to `res.fgpack` with xdelta3 and uses
`res.goo.x2m` to place the resulting bytes. The final file was
914,161,352 bytes and matched installer MD5
`fae4a38230d976e95eafc3bc63f62deb`. The output is replaced only after this
check. The verified archive cache retains the precursor for resume.


The full run on extended.13 verified the four required archive checksums,
all extracted-file CRCs and all four installer MD5 entries. A second
automatic run reused the archive checkpoints and accepted the already
patched output. On WSL, set `-o` to a separate directory such as
`INPUT/extract` when the source archives already live under `Games`.


## Inner pack (`inner.fgpack`)

Alcuni installer (verificato su LEGO 2K Drive) estraggono `inner.fgpack` e la patch
`inner.fgpack.x5`. fitunpack riproduce in modo nativo i due passaggi dell'installer,
senza eseguire i suoi programmi:

1. `oggfsb.py` sostituisce `fsb.exe`: riunisce i pacchetti Vorbis degli stream Ogg
   in un file FSB5. L'output è identico byte per byte a quello di `fsb.exe` sul
   pacchetto di LEGO 2K Drive.
2. `hpatchz` applica `inner.fgpack.x5`. Il risultato è un archivio FreeArc
   non compresso con i file finali.

I file mancanti vengono pubblicati solo se tutti corrispondono agli MD5
dell'installer. `inner.fgpack` e la patch restano nella cartella; `--cleanup` li
rimuove. Per completare un'estrazione già fatta:

```bash
fitunpack REPACK --postprocess-only -o OUTPUT
```

## Patch dell'installer e lingua (`Patch.pak`, `*.x2`)

Alcuni repack (Spider-Man Shattered Dimensions) estraggono la versione russa del
gioco e la trasformano dopo l'estrazione. fitunpack fa gli stessi passaggi senza
eseguire programmi Windows come processi e senza Wine:

1. `Data/Patch.pak` (RTPatch). `_native/rtpatch.cpp` carica la `patchw32.dll` a
   32 bit dell'installer (accettata solo con l'hash verificato). La DLL vede la
   cartella del gioco come `C:\g` in copia su scrittura: l'originale è solo letto,
   i file modificati finiscono in un'area separata.
2. `nome.x2`: dimensione finale a 64 bit, poi record offset/lunghezza/byte
   (`litpatch.py`).
3. `--language ita`: copia `ita/...` nella cartella del gioco e verifica tutto
   contro `ita/_Redist/fitgirl.md5`. Con `rus` le patch non si applicano.

Ogni file viene pubblicato solo se il suo MD5 è nel manifest dell'installer o in
un elenco `<lingua>/_Redist/fitgirl.md5`. Senza `--language` l'output resta
`FINAL_OUTPUT_UNVERIFIED`.

Il caricatore RTPatch fornisce solo le funzioni di Windows usate da quella DLL:
una funzione mancante ferma tutto con il suo nome. È compilato con `g++ -m32
-nostdlib`, quindi non richiede le librerie a 32 bit.
