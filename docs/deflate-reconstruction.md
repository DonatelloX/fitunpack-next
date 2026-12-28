# Ricostruzione DEFLATE e XTool legacy

`fitunpack-recon` ([sorgente](../rust/recon)) è un binario Rust opzionale. Separa
uno stream DEFLATE in testo in chiaro e metadati e lo ricostruisce bit per bit.
Il motore nativo lo usa per gli stadi `precomp` e `pref`, mai in automatico: vedere
il [contratto del worker](recon-worker.md). I descrittori dei backend stanno in
[deflate_backends.json](../fitunpack/_native/deflate_backends.json), letto sia da
Rust sia da Python.

## Implementazioni pubbliche valutate

Rilevazione del 2026-12-15.

| | ytool | preflate-rs | preflate | precomp-cpp | farc |
| --- | --- | --- | --- | --- | --- |
| Revisione | `c5083b0` (0.9.9q) | `4c1c833` (0.8.0) | `609eefa` (0.3.5) | `a11b077` (0.4.8 dev) | `3ab222b` (1.3.0) |
| Licenza | MIT; alcune parti vendorizzate senza licenza dichiarata | Apache-2.0 | Apache-2.0 | Apache-2.0 nel file LICENSE; il binario stampa ancora "Free for non-commercial use" | MIT o Apache-2.0 |
| Manutenzione | Attiva | Attiva | Ferma dal 2018 | Ultimo commit giugno 2025 | Attiva |
| Linux x86-64 | Release pubblicate, non compilato qui (serve Free Pascal) | Compilato, 80 test del core superati | Compila solo con flag aggiuntivi | Compilato | Compilato |
| ARM64 | Nessuna release dichiarata | Compilato | Non provato | Non provato | `farc-core` compilato |
| Formato | `XTP1`/`XTP2` | Correzioni con byte di versione `0x81` | Diff 0.3.5 | PCF | Legge `xt09`, XTL0, PCF, diff 0.3.5, HIF |
| Encoder / decoder | Sì / sì | Sì / sì | Sì / sì | Sì / sì | No / sì |
| Legge XTool legacy | No | No | No | No | In parte |
| Integrazione | No: altro formato e Pascal | Sì, come crate | Solo come encoder di riferimento | Solo come encoder di riferimento | Sì, `farc-core` come crate |

- **preflate-rs 0.7.6**, l'ultima su crates.io, dipende da `cabac`, che è LGPL-3.0.
  La 0.8.0 ne include un sottoinsieme proprio e non ha più quella dipendenza. Per
  questo si usa la revisione Git.
- **preflate su Linux** richiede
  `-include cstdint -D_ftelli64=ftello64 -D_fseeki64=fseeko64`. Il target
  `preflate_demo2` basta.
- **farc non compila da un clone pulito**: il suo `.gitignore` esclude `*.bin` e
  manca `brotli/dictionary.bin`. [prepare.sh](../rust/prepare.sh) lo scarica da
  google/brotli 1.1.0 e ne controlla lo SHA-256.
- **I metadati non sono intercambiabili.** Un diff preflate 0.3.5 e le correzioni
  di preflate-rs si rifiutano a vicenda (`test_preflate_formats_are_not_interchangeable`).

## Backend

| Backend | Operazioni | Stato | Memoria massima misurata |
| --- | --- | --- | ---: |
| `zlib` | Separa e ricostruisce | SYNTHETICALLY_VALIDATED | 242 MiB |
| `preflate-rs` | Separa e ricostruisce | SYNTHETICALLY_VALIDATED | 557 MiB |
| `preflate` | Ricostruisce | SYNTHETICALLY_VALIDATED | 263 MiB |
| `precomp` | Ricostruisce da PCF senza compressione | SYNTHETICALLY_VALIDATED | 375 MiB |
| `reflate` | Ricostruisce, solo con `--allow-unvalidated` | FIXTURE_UNAVAILABLE | non misurata |

La memoria è il picco osservato con 128 MiB di testo, il limite imposto dal
programma. Non è un tetto garantito.

`zlib` rifiuta gli stream che zlib non riproduce. Due casi prodotti da zlib stessa
possono essere rifiutati: i punti di flush e il livello 0, i cui blocchi dipendono
dal buffer del chiamante.

## Livelli di XTool legacy

| Livello | Dove | Note |
| --- | --- | --- |
| Identificazione del contenitore | `xtool/framing.rs`, `classify` in Python | Dai byte, mai dal nome del metodo |
| Chunk e record | `farc_core::codecs::xt09` | Già presente in farc, riusato |
| Registro dei codec | `xtool/registry.rs` | Solo codec 1 → `reflate` |
| Dispatcher | `xtool/dispatch.rs` | Implementa `PartRestorer` di farc |
| Ricostruzione | `backend.rs`, `zlib.rs` | |
| Integrità | `verify.rs` | Dimensione, SHA-256, nessuna sovrascrittura |

`xtool-inspect` valida il framing e conta i record per codec senza decodificarli:
un framing valido con record senza decoder risulta `decoders_complete: false`.

**Codec 0.** Nel sorgente pubblico di XTool 0.7.9 (`PrecompZLib.pas`) la famiglia
zlib numera 0 zlib, 1 reflate, 2 preflate, 3 png. Il codec 1 di `xt09` coincide,
quindi il codec 0 potrebbe essere zlib. È un'ipotesi: nessuna fonte conferma che il
contenitore 0.9 usi la stessa tabella. Il codec 0 resta senza decoder.

## Fixture

[tests/codec_fixtures](../tests/codec_fixtures) contiene 85 file (circa 1 MB) con
dati sintetici. Il manifest registra hash, encoder, versione e parametri.

- **Stream DEFLATE**: zlib 1.3.1 (tutti i livelli, cinque strategie, finestra
  ridotta, flush), GNU gzip, zopfli, 7-Zip, zlib di Chromium, libdeflate,
  Info-ZIP; contenitori raw, zlib, gzip, PNG e ZIP.
- **Forme precompresse**: diff preflate e PCF degli encoder di riferimento, e XTL0
  con record preflate, con e senza GUID.

L'output atteso è sempre l'input dell'encoder. Il contenitore XTL0 è scritto dal
generatore secondo il sorgente pubblico 0.7.9; i record al suo interno vengono
dall'encoder di riferimento. Per rigenerare:
`python3 -m tests.codec_fixtures.generate --preflate BIN --precomp BIN`.
Encoder di versioni diverse cambiano gli hash.

## Benchmark

Una sola esecuzione per riga, 4 CPU, WSL2, 128 MiB di testo sintetico, scrittura
e SHA-256 inclusi. [Script](../benchmarks/recon_bench.py).

| Backend | Operazione | Tempo | MiB/s |
| --- | --- | ---: | ---: |
| `zlib` | Separa e verifica | 19,1 s | 6,7 |
| `zlib` | Ricostruisce | 7,9 s | 16,2 |
| `preflate-rs` | Separa e verifica | 21,2 s | 6,0 |
| `preflate-rs` | Ricostruisce | 5,1 s | 24,9 |
| `preflate` | Ricostruisce | 15,3 s | 8,4 |
| `precomp` | Ricostruisce | 15,2 s | 8,4 |

## Compilazione

```bash
rust/prepare.sh
cd rust/recon && cargo build --release --locked
FITUNPACK_TEST_RECON=target/release/fitunpack-recon python3 -m pytest -q ../../tests/test_codec_fixtures.py
```

Serve Rust 1.99.1 o successivo. Il binario ARM64 è stato compilato ma non eseguito.
Dipendenze con licenze permissive (MIT, Apache-2.0, BSD, Zlib, CC0, Unicode).

## Limiti residui

- `xt` resta PARTIALLY_IMPLEMENTED: nessun decoder per il codec 0, nessuna fixture
  per il codec 1.
- I record Reflate in XTL0 sono verificati con [XTool ufficiale](codec-resolution.md#stream-di-xtool-ufficiale).
  `recon-0.3.0` li dichiara ancora `FIXTURE_UNAVAILABLE` e chiede `--allow-unvalidated`.
- Nessun archivio reale completo per `xt` e `xt2u`: entrambi restano fuori da `--auto`.
- Gli stream sono elaborati interi in memoria, fino a 128 MiB, tranne PCF con `decode`.
