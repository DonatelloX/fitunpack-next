# Checklist della sessione fitunpack-next

Gli stati riguardano il requisito specificato in ogni riga. Una fixture
sintetica certifica soltanto il comportamento che esercita. La tabella
dei codec distingue la prova sintetica dalla corrispondenza sui campioni
reali. Percorsi di prova e contenuti protetti sono conservati localmente.

| Requisito | Stato | Evidenza o limite residuo |
| --- | --- | --- |
| Individuare i checkout e la baseline | COMPLETATO E VALIDATO | `~/fitunpack` e `~/fitunpack-codec-work/sources/farc`. Baseline Git locale e digest del binario Rust conservati |
| Confrontare farc upstream, registry, catene e pipeline | COMPLETATO E VALIDATO | `main` coincidente con `3ab222b` al controllo GitHub. Separati XTool 0.9, XTL0, dispatch e worker CLS |
| Licenze dei componenti e dei candidati Yaz0 | COMPLETATO E VALIDATO | [Analisi farc](next-validation.md#revisioni-e-baseline) e [confronto Yaz0](odyssey-postprocess.md#ricompressione-lossless). Il pacchetto contiene il worker originale fitunpack |
| Identificare `ktsr` | COMPLETATO E VALIDATO | `arc.ini` indirizza a un filtro dedicato. Le stringhe del worker identificano contenitori KTSR, chiavi e un autotest Blowfish |
| Decoder `ktsr` nella catena Pokopia | NON SUPPORTABILE | Il worker osservato richiede una trasformazione con chiavi. Il profilo resta escluso entro il vincolo sulla cifratura |
| `xt` legacy / Reflate | SPERIMENTALE | Chunk letterali verificati. Reflate verificato con l'encoder ufficiale. Record codec 0 non supportati. [Dettagli](xtool-families.md) |
| `xt2u` / XTL0 | SPERIMENTALE | Fixture zlib e LZ4, con e senza GUID. La copia locale RPG è incompleta; nessun errore del decoder dimostrato. [Dettagli](xtool-families.md) |
| `xt4mkw1–5` via fitunpack nativo | COMPLETATO E VALIDATO | Profilo precedente con cinque stadi, correzioni Zstandard e CRC reali. Il nuovo planner indirizza fg-01 al motore nativo e verifica gli helper decodificati da farc |
| Nuova estrazione integrale MKW con modalità mista e ricostruzione finale | COMPLETATO E VALIDATO | Tre archivi verificati tramite farc/native/farc, cinque stadi XTL0, ripresa dal contenuto già estratto e 39/39 MD5 finali |
| `rzwb`, `rzs`, `delta`, `srep`, `dispack070` e `magic2` | COMPLETATO E VALIDATO | Evidenze sui campioni reali e fixture come da matrice. rzwb mantiene il confronto precedente su 275 file e il nuovo confronto Odyssey byte per byte su 20 file, con rifiuto della mutazione CRC |
| Registro codec e classificazione di formato, profilo e dipendenza | COMPLETATO E VALIDATO | Dati e pianificazione in `fitunpack/compatibility.py`. I nomi di metodi sperimentali non entrano nella selezione automatica |
| `--auto` su ogni archivio e modalità forzate | COMPLETATO E VALIDATO | Prova mista CRC farc/native in un'operazione e smoke test della wheel installata |
| Scambio di flussi fra decoder a livello di singolo stadio | NON IMPLEMENTATO | Valutato; la selezione resta per archivio e i checkpoint servono il backend che li ha prodotti |
| Worker esterni selezionati automaticamente | NON IMPLEMENTATO | Resta disponibile `--external` esplicito. Nessun worker arbitrario da configurazione viene attivato |
| Preflight codec e post-processing, doctor e pin farc | COMPLETATO E VALIDATO | Comandi reali su Odyssey, Pokopia e MKW. `--doctor` mostra eseguibile, versione, commit, registrazioni e dipendenze disponibili |
| Ordinamento archivi fornitore e consumo degli helper | COMPLETATO E VALIDATO | Staging reale di MKW fg-03 e test di ordinamento, più controlli SHA-256 prima dell'uso degli helper |
| CRC, SHA-256, MD5 e fallimento senza tentativi alternativi | COMPLETATO E VALIDATO | Test di payload alterati, hash degli eseguibili e confronto manifest finale |
| Pausa interattiva e ripresa del processo | COMPLETATO E VALIDATO | `--interactive-pause`, tasto P, test PTY su processo e worker figlio. Ctrl+C cancella anche da pausa. RAM e scratch restano associati al processo sospeso |
| Resume e pubblicazione verificata senza sovrascrivere conflitti | COMPLETATO E VALIDATO | Test sorgente e CLI installata. Ripresa a livello archivio per farc e livello stadio per native; cache Yaz0 verificata con test |
| Configurazione RAM, streaming e avanzamento | PARZIALMENTE IMPLEMENTATO | Budget storico SREP configurabile e flusso Rust streaming. `--ram-limit-mb` limita fitunpack e tutti i worker. Il percorso nativo usa file intermedi per la ripresa |
| Misure CPU, throughput, RAM e disco | COMPLETATO E VALIDATO | Benchmark reali farc, Yaz0, NCA e MKW. Picco scratch campionato e tempi per stadio disponibili nei log |
| Sei fallimenti HDiffPatch e post-processing farc | COMPLETATO E VALIDATO | Patch del generatore test e 101 test core passati. Mantiene `hpatchz` come backend della ricostruzione MKW |
| Suite fitunpack-next | COMPLETATO E VALIDATO | 253 test con farc presente, compresi pulizia, spazio, pausa, CRC, routing, ricostruzione e resume |
| Intera suite Rust priva di fallimenti | PARZIALMENTE COMPLETATO | Due test PCF risolti con Precomp originale. Due test patch senza i file di partenza upstream |
| Natura effettiva di `.nca.map`, `.nca.sml`, `.x2` e componente produttore | COMPLETATO E VALIDATO | Metadati FreeArc, CRC sulle copie di D:, analisi statica x2 e ricostruzione NCA con MD5 esatto |
| Ripresa Odyssey, assemblaggio non crittografico e ricompressione | COMPLETATO E VALIDATO | 4.666 FGU, 4.968 collocazioni, correzioni ai soli header Yaz0, NCA da 6.203.061.760 byte identico al manifest |
| Confrontare oead, syaz0, Wiimms e YazTool | COMPLETATO E VALIDATO | Analisi sorgente e licenze. Prove dinamiche per oead, syaz0, il profilo equivalente a Wiimm e il kernel YazTool |
| Registro ricompressione distinto dai decoder | COMPLETATO E VALIDATO | `fitunpack/recompress.py`, profilo, formato, limite, dipendenza nativa, validazione e stato |
| Audit dei finali, mancanti, corrotti, intermedi e aggiuntivi | COMPLETATO E VALIDATO | Fixture e audit reale Odyssey. Stati di estrazione, post-processing e finali distinti |
| `--verify-final` e `--postprocess-only` | COMPLETATO E VALIDATO | Wheel installata con audit Odyssey da 46 MD5. Lo smoke test di post-processing ricostruisce due volte da una fixture, con cache e senza chiamare FreeArc |
| `--cleanup`, `--cleanup-dry-run` e `--keep-intermediate` | COMPLETATO E VALIDATO | Installer sintetico completo. Eliminazione solo dopo tutti gli MD5 del manifest. Non eseguita sugli alberi reali |
| Stima dello spazio, hard link e avanzamento | COMPLETATO E VALIDATO | Test sintetici, ext4 e DrvFS. La stima del picco è approssimata per le catene XTool |
| Pausa, ripresa e interruzione su farc, native ed external | COMPLETATO E VALIDATO | Test PTY della CLI con worker sostitutivi lenti. farc e `srep` reali verificati con extended.6 su dati sintetici |
| Profili reali con extended.5 e extended.6 | NON RIESEGUITO | Valgono le prove di extended.4 |
| Distribuire i risultati senza scrivere su H: o eseguire installer | COMPLETATO E VALIDATO | Operazioni in lettura sui campioni, scratch Linux e pubblicazione verificata su D:. Nessun worker proprietario sconosciuto o script del pacchetto avviato |
| Installazione stabile e sessione WSL2 nuova | COMPLETATO E VALIDATO | Versione 1.0.0+extended.6, farc 1.3.0 con digest pinned, smoke test da nuovo processo WSL2, ambiente precedente conservato |
| Dipendenze runtime indipendenti da `target` e scratch | COMPLETATO E VALIDATO | Shebang in virtualenv versionato, binario farc in libexec, ELF senza RPATH di compilazione, tool su percorsi stabili e worker rigenerabili |
| Destinazione predefinita per archivio | PARZIALMENTE IMPLEMENTATO | `/mnt/d/Games` e sottocartelle per archivi autonomi. Gli installer che richiedono un albero condiviso mantengono la struttura del profilo |
| Git locale, repository privato e wiki per agenti | COMPLETATO E VALIDATO | Commit separati, main privato e [indice wiki](wiki/README.md) con [AGENTS.md](../AGENTS.md) |
| Uso finale, rollback e directory eliminabili | COMPLETATO E VALIDATO | [Istruzioni release](release.md#uso). Conservare qualsiasi directory usata dalla validazione in corso |

## Copertura hardware e di runtime

| Prova | CPU utente + sistema | Tempo reale | RSS massimo | Disco |
| --- | ---: | ---: | ---: | --- |
| MKW fg-02 con farc | 5,87 + 6,47 s | 38,37 s | 559.432 KiB | 194.412.613 byte finali, 379.872 blocchi di output osservati da `time` |
| Odyssey fg-05 con farc | 0,44 + 0,26 s | 2,28 s | 54.196 KiB | 9.280.802 byte finali, 18.240 blocchi di output |
| Pokopia fg-02 con farc | 6,79 + 0,95 s | 17,99 s | 497.876 KiB | 150.806.487 byte finali e 38 CRC verificati |
| Ricompressione e prova indipendente del FGU da 162.577.416 B | 13,05 + 4,70 s | 90,28 s | 268.616 KiB | 86.934.180 byte Yaz0 |
| Assemblaggio reale Odyssey e ultimo tratto di ricompressione | 50,48 + 42,99 s | 12 min 44,51 s | 300.576 KiB | 4.592.236.858 byte di frammenti, 6.203.061.760 byte del candidato NCA |
| MKW, run misto fino al primo tentativo di patch | 3.959,06 + 769,46 s | 9 h 02 min 48 s, incluse sospensioni WSL | 2.115.168 KiB | Picco scratch campionato 107.387.105.767 byte. CRC verificati su tutti e tre gli archivi |
| Ripresa post-processing MKW con Zstandard 1.4.0 | 67,85 + 41,83 s | 12 min 09,07 s | 50.064 KiB | 23.368.463.054 byte finali, 47.034.264 blocchi di output osservati da `time`, 39/39 MD5 |
| Copia e verifica read-back Odyssey su D: | 23,52 + 16,73 s | 25 min 01,40 s | 34.648 KiB | 6.203.061.760 byte copiati, riletti e pubblicati dopo MD5 |
| Audit finale Odyssey dalla versione installata | 11,81 + 5,71 s | 18 min 29,50 s | 31.736 KiB | 46 MD5 verificati. Lettura soltanto |

Il binario farc usa librerie di sistema. `srep`, `fitunpack-dispack` e
`hpatchz` risolvono a file in `~/.local/bin`. `innoextract`, `g++`,
`zstd` e `7z` risolvono sotto `/usr/bin`. I worker fitunpack sono
compilati a partire dai sorgenti della wheel in una cache rigenerabile.
Il worker MKW installato è staticamente collegato a Zstandard 1.4.0
e il suo ELF richiede soltanto libc. La wheel locale ha SHA-256
`8d14b0a42236ea9c4e0a5aa2783039e23a4132840929b484bf717c229abf9da3`.

## Directory eliminabili dopo le verifiche

- `~/fitunpack-codec-work/farc-next-build` e
  `~/fitunpack-codec-work/sources/farc/target` contengono build Cargo.
  L'eseguibile installato in libexec è indipendente. Conservare queste
  directory finché sono in esecuzione i test che le usano.
- `~/fitunpack-codec-work/validated/yaz0-research` contiene i prototipi,
  frammenti compressi e il candidato Linux. È eliminabile una volta
  convalidata la copia finale su D: e completati i benchmark.
- `~/fitunpack-codec-work/validated/next-farc-bench.GqvTsQ`,
  `~/fitunpack-codec-work/validated/next-hdiff-fixture` e
  `~/fitunpack-codec-work/validated/next-xt-prefix` sono scratch di
  ricerca. Mantenerli durante i test o se servono per riprodurre le prove.
- `~/.cache/fitunpack/bridges` si rigenera con gli strumenti di
  compilazione già installati. La rimozione forza una nuova compilazione
  dei worker necessari.
- `~/fitunpack-codec-work/sources/zstd-1.4.0` serve per ricompilare il
  worker MKW. Il binario installato è statico e si trova in libexec.
- `/tmp/fitunpack-release.*` e `/tmp/fitunpack-mkw-release.*` sono
  snapshot usati per costruire le wheel. Si possono rimuovere dopo
  l'installazione e la verifica della wheel.
- Conservare gli intermedi nella destinazione Odyssey, gli ambienti
  della release e del rollback e i binari in
  `~/.local/libexec/fitunpack-next`. La directory
  `~/fitunpack-codec-work/validated/next-mixed`, con la copia MKW verificata e i
  suoi checkpoint, è stata eliminata il 2026-12-16. I valori della prova sono nel
  [rapporto di validazione](next-validation.md).
