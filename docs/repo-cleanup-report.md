# Report sui file inutili

Controllo del 15 dicembre 2026 su riferimenti, import, dimensioni e storia Git.
**Nessun file è stato eliminato.**

## Esito

Nel codice versionato non ci sono file morti evidenti: ogni modulo Python e ogni
worker nativo è importato o compilato. Lo spazio occupato è quasi tutto fuori
dalla repo, in `~/fitunpack-codec-work/validated` (110 GB).

## Nella repository

| File | Dimensione | Valutazione | Proposta |
| --- | ---: | --- | --- |
| `claude-desktop_19.9903.1_amd64.deb` | 14,1 MB | Installer di un altro programma, estraneo al progetto | Spostare fuori. Una volta nel Git resta nella storia |
| `packaging/aur/*/PKGBUILD.in` | 2,5 kB | Pacchetti Arch del progetto di origine, non citati né aggiornati qui | Eliminare se Arch non interessa |
| `native/razor_probe.py`, `native/magic2-probe.py` | 4 kB | Sonde manuali, citate solo da commenti e note. La pipeline non le usa | Conservare come documentazione, oppure eliminare con le note |
| `native/ytool-investigation.md`, `native/zstd-notes.md`, `native/srep-provenance.md` | 19 kB | Note di ricerca non collegate da altri documenti | Collegare dalla wiki |
| `fitunpack/_native/magic2-test.cpp` | 4,5 kB | Usato dai test, ma finisce anche nella wheel | Spostare in `tests/` |
| `docs/implementation-report.md`, `docs/extended-codecs.md`, `docs/farc-evaluation.md`, `docs/native-decoder.md` | 25 kB | Documenti storici, già indicati come tali nella wiki | Unire in un solo documento storico |

Cache locali ignorate da Git e rigenerabili, circa 1,5 MB: `build/`,
`fitunpack.egg-info/`, `.pytest_cache/`, `__pycache__/`.

## Fuori dalla repository

| Percorso | Dimensione | Valutazione |
| --- | ---: | --- |
| `validated/next-mixed` | 90 GB | Eliminata il 2026-12-16. Esito e MD5 della prova MKW sono nel [rapporto di validazione](next-validation.md); i log restano in `validated` |
| `validated/yaz0-research` | 12 GB | Prototipi e candidato NCA. Eliminabile se la copia finale su D: è ancora valida |
| `validated/xt2u-final` | 2,2 GB | Copia RPG incompleta e output interrotto: non servono come prova. Conservare `metadata.json` e `farc-decode.log` |
| `validated/mk8`, `validated/ody`, `validated/rzs` | 2,9 GB | Campioni delle prove precedenti |
| `sources/farc/target`, `farc-next-build` | 1,9 GB al massimo | Build Cargo rigenerabili. Il binario installato è indipendente |
| `probe/` | 944 MB | Esperimenti iniziali su SREP, non citati dalla documentazione |
| `wheels/` | 1,6 MB | Build precedenti a `final-wheels/` |
| `releases/1.0.0+extended.2` e `.3` | 28 MB | Superate. Conservare almeno le ultime due release per il rollback |

## Ordine consigliato

1. Spostare il `.deb` fuori dalla repo.
2. Eliminare `probe/` e le build Cargo: nessuna perdita di evidenze.
3. Verificare la copia su D: e poi eliminare `yaz0-research`.
4. `next-mixed`: fatto.
