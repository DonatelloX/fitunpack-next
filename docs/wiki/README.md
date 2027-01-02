# fitunpack-next wiki for agents

fitunpack is a Linux CLI for verifying and extracting FitGirl repacks. It
selects a decoder for each FreeArc archive and reconstructs supported installer
layouts without running the installer. This wiki documents entry points, project
invariants and validation results.

## Find the page for your task

| Task | Page |
| --- | --- |
| Find the module that owns a behavior, an exit code or a variable | [Architecture](architecture.md) |
| Change backend selection, a codec, the preflight or the installer reports | [Extraction and codec routing](extraction.md) |
| Run an authorized Linux decoder or compare it with a Windows original | [Local stage decoders](stage-decoders.md) |
| Change resume data, publication, disk use, memory or pause | [Runtime and resume](runtime.md) |
| Fix a file extracted to the wrong folder | [Installer path layout](runtime.md#installer-path-layout) |
| Change reconstruction, the final MD5 check or cleanup | [Final output](postprocessing.md) |
| Run the tests, build a release or roll back | [Validation and release](operations.md) |

## Rules that apply everywhere

- Report four results separately: decoder readiness, archive checksum, CRC of the
  extracted files, installer MD5 of the final output. None implies the next.
- A method name only tells where dispatch starts. The stream header and the pinned
  profile decide whether the bytes are supported.
- Promoting a codec to supported for automatic selection takes a complete,
  authorized real archive. The XTool fallback reports decoder validation as
  pending until extraction.
- Keep source archives, resume data and earlier releases until the result is verified.
- Do not commit samples, keys, proprietary helpers or logs that describe them.

## Reference documents

Most of these reports are in Italian.

| Topic | Document |
| --- | --- |
| Codec states, families and aliases, path safety, verification receipts | [Codec registry](../codec-registry.md) |
| Methods by backend | [Compatibility matrix](../compatibility-matrix.md), [codec matrix](../next-validation.md#matrice-codec) |
| Test results and benchmarks by release | [Validation report](../next-validation.md), [I/O performance](../io-performance.md) |
| XTool families, the `xt3u` case, records with a decoder, promotion criteria | [XTool families](../xtool-families.md) |
| XTL0 generations, farc patch, Reflate, codec blockers | [Codec resolution](../codec-resolution.md) |
| DEFLATE reconstruction and the `fitunpack-recon` worker | [Backends](../deflate-reconstruction.md), [worker contract](../recon-worker.md) |
| FreeArc worker, installer inventory, component registry | [Installer components](../installer-components.md) |
| `ktsr` and legacy `xt` | [Pokopia installer components and verification results](../pokopia-case.md) |
| Odyssey format and manifest | [Odyssey case](../odyssey-postprocess.md) |
| PFS0/NSP containers | [CLI](../pfs0-tool.md), [API](../pfs0-api.md), [validation](../pfs0-validation.md) |
| External programs | [External tools](../tools.md) |
| Installation and rollback | [Release](../release.md) |
| Open work, pending decisions and external blockers | [To-do list](../todo.md) |

Snapshots of one date or cycle. Check their claims against the code:
[extended.9 report](../extended.9-report.md),
[requirements of extended.6](../requirements-matrix.md),
[session checklist](../session-checklist.md),
[cleanup report](../repo-cleanup-report.md),
[implementation report](../implementation-report.md),
[farc evaluation](../farc-evaluation.md),
[native decoder](../native-decoder.md),
[extended codecs](../extended-codecs.md).
