# Contratto del worker fitunpack-recon

`fitunpack-recon` è un processo separato, opzionale. API 1, versione 0.3.1. Il
client Python è `Worker` in [reconstruction.py](../fitunpack/reconstruction.py).
`api_version` cambia solo quando un comando, un campo o un codice di uscita cambia
significato; il client rifiuta ogni altra versione.

| Comando | Risultato JSON su stdout |
| --- | --- |
| `version` | `worker`, `version`, `api_version` |
| `capabilities` | Anche `commands`, `in_memory_limit`, `backends` |
| `probe INPUT` | `format`, `version`, `backend` (o `null`), `reason` |
| `decode BACKEND INPUT OUTPUT (--size N \| --max-size N)` | `size`, `sha256` |
| `verify BACKEND INPUT --sha256 HEX (--size N \| --max-size N)` | Come `decode`, senza scrivere |
| `verify BACKEND PLAIN METADATA --sha256 HEX --size N` | Come sopra, per i formati separati |
| `xtool-scan INPUT [--outer METODO] [--max-size N] [--timeout S]` | Formato, metodo XTool, record con decoder ed evidenza, `complete` |
| `xtool-restore-profile INPUT OUTPUT --size N --sha256 HEX` | `size`, `sha256` |

- `xtool-scan` (da 0.3.0) annulla in memoria gli stadi di `--outer` e legge lo stream
  XTL0 sottostante. Non scrive file. Vedere le [famiglie XTool](xtool-families.md).
- `xtool-restore-profile` decodifica il profilo XTool 0.9 con chunk da 16 MiB. Il
  client richiede la dimensione e lo SHA-256 del solido validato.
- `--offset` e `--length` selezionano un intervallo di `INPUT`, per esempio un
  blocco dentro un archivio, senza copiarlo.
- `decode` accetta solo un input che dichiara da sé formato e versione. Oggi
  PCF 0.4.8 e, da 0.3.0, XTL0 (`xtool-xtl0`), i cui record sono controllati prima. Non prova decoder a caso: un input diverso è un errore.
- L'output è un file nuovo, mai sovrascritto, rimosso se un controllo fallisce. Se
  il processo viene ucciso può restare parziale: la pipeline lo scarta perché manca
  il marcatore di completamento.
- `verify` senza `--sha256` è un errore d'uso: non ci sarebbe nulla da confrontare.

| Uscita | Significato |
| ---: | --- |
| 0 | Riuscito |
| 1 | Dati non validi, troncati, incoerenti, o errore di I/O |
| 2 | Uso non corretto |
| 3 | Formato, versione o backend non supportato |
| Altro | Terminato in modo anomalo, per esempio memoria esaurita: nessun output è accettato |

I comandi `backends`, `split`, `restore`, `restore-container`, `xtool-inspect` e
`xtool-restore` restano disponibili per diagnosi e fixture.

## Uso nella pipeline

I metodi FreeArc `precomp` e `pref` indicano un file Precomp PCF. Il motore nativo
li passa al worker, che controlla l'header prima di decodificare. Servono `--native`
(oppure `--farc`, che ha un proprio decoder) e il worker installato: senza worker il
rapporto indica `MISSING_DEPENDENCY`. `--auto` non li sceglie, perché manca un
archivio reale completo. Dalla 0.3.0 anche gli alias XTool usano il worker con `--native`.

## Matrice dei backend

| | zlib | preflate-rs | preflate | Precomp |
| --- | --- | --- | --- | --- |
| Input per separare | DEFLATE grezzo prodotto da zlib | DEFLATE grezzo | Nessun encoder incluso | Nessun encoder incluso |
| Dati ausiliari | `ZP01`, 8 byte | Correzioni, versione `0x81` | Diff 0.3.5 | Nel contenitore PCF |
| Output | DEFLATE grezzo | DEFLATE grezzo | DEFLATE grezzo | File originale |
| Versione | zlib 1.4 | 0.8.0 (`4c1c833`) | 0.3.5 | 0.4.8, senza compressione interna |
| Encoder / decoder | Sì / sì | Sì / sì | No / sì | No / sì |
| Bit-exact | Sì, oppure rifiuta | Sì | Sì | Sì |
| Streaming | No | No | No | Sì, con `decode` e `verify` |
| Limite di output | 128 MiB | 128 MiB | 128 MiB | Quello dichiarato dal chiamante |
| Memoria misurata a 128 MiB | 242 MiB | 557 MiB | 263 MiB | 375 MiB in memoria |
| Licenza | Zlib | Apache-2.0 | MIT o Apache-2.0 | MIT o Apache-2.0 |
| Validazione | Sintetica | Sintetica | Sintetica | Sintetica |

Un PCF con un solo blocco letterale da oltre 4 GiB è stato decodificato con lo
spazio di indirizzi limitato a 512 MiB.

**Interoperabilità.** I metadati di un backend non sono leggibili dagli altri:

| Metadati di | zlib | preflate-rs | preflate | Precomp |
| --- | --- | --- | --- | --- |
| zlib | Sì | No | No | No |
| preflate-rs | No (provato) | Sì | No (provato) | No |
| preflate 0.3.5 | No | No (provato) | Sì | No |
| PCF | No | No | No | Sì |

`(provato)` indica un rifiuto verificato da un test; gli altri "No" derivano dai
formati diversi. Precomp usa preflate al suo interno, ma il contenitore PCF non è un
diff preflate. `reflate` resta escluso in `recon-0.3.0`, anche se ora ha una fixture indipendente.

Test: [test_recon_worker.py](../tests/test_recon_worker.py) e
[test_codec_fixtures.py](../tests/test_codec_fixtures.py) coprono input troncati,
versioni estranee, dimensioni e digest errati, dati in coda, memoria esaurita e
worker incompatibili.
