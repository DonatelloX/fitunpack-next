# Cose da fare

Aggiornato il 2026-12-17. Togliere una voce quando è chiusa e registrarne la prova nel
documento collegato.

## Pronte da eseguire

| Voce | Perché | Come |
| --- | --- | --- |
| Riunire le cartelle di lavoro | `~/fitunpack-codec-work` occupa 47 GB, di cui 27 in `validated`. Contiene anche prove, copie di ripristino e i worktree delle release | Decidere che cosa conservare, poi eliminare |

## Da sviluppare

| Voce | Stato |
| --- | --- |
| Opzioni XTL0 fino a 0.7.3 nel worker nativo | Le legge solo il [farc modificato](codec-resolution.md), da scegliere con `FITUNPACK_FARC` |
| Evidenza di `lz4` e delle correzioni Zstandard | Ora c'è una fixture ufficiale. Aggiornare insieme `XTOOL.subcodecs` e `xtl0.rs` |
| Record `png`, `lz4f` e `zstd` | Decoder presente, nessuna fixture |

## Da decidere

- farc modificato: installato, ma non predefinito.
- `fitunpack-freearc`: compilato e provato, ma non installato.
- Segnalazione agli autori di farc sulle generazioni di XTL0: bozza non inviata.

## Bloccate

| Voce | Serve |
| --- | --- |
| `xt` codec 0 | Formato dei dati o campione autorizzato |
| `xt` codec 1 | Un contenitore reale autorizzato: Reflate è già verificato |
| `ktsr` | Il worker legge la chiave dal contenitore. Serve un decoder Linux autorizzato, con confronto byte per byte e verifica del CRC e dell’MD5 di `Pokopia.nup`. Vedi il [caso Pokopia](pokopia-case.md) e il [backend per decoder locali](wiki/stage-decoders.md). |
| Codec in `--auto` | Un archivio reale completo e autorizzato per ogni tipo di record |
| Catena `xt3u` con Magic2 su dati propri | Un encoder Magic2 utilizzabile |
