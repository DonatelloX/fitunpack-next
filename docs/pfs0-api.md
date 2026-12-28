# API Python di pfs0tool

Il package `pfs0tool` usa solo la libreria standard e non importa nulla da
fitunpack. I nomi pubblici sono quelli di `pfs0tool.__all__`.

## Esempio

```python
import pfs0tool

plan = pfs0tool.plan_create("out/container.pfs0", input_dir="in", include=["*.bin"])
print(plan.layout.container_size, [file.container_name for file in plan.files])

result = pfs0tool.create(plan, resume=True, write_manifest=True)
print(result.verified)

report = pfs0tool.verify("out/container.pfs0", manifest="out/container.pfs0.manifest.json")
pfs0tool.extract("out/container.pfs0", "copy")

with pfs0tool.Container("out/container.pfs0") as container:
    buffer = bytearray(1 << 20)
    for entry in container.entries:
        for chunk in container.chunks(entry, buffer):
            pass  # `chunk` is valid until the next iteration.
```

## Funzioni

| Funzione | Risultato |
| --- | --- |
| `plan_create(output, *, input_dir, inputs, manifest, base_dir, include, exclude, recursive, symlinks)` | `Plan`: sorgenti, offset e byte esatti dell'header. Non scrive nulla |
| `preflight(plan, *, overwrite, resume, write_sha256, write_manifest)` | Controlla destinazione, limiti e spazio |
| `required_space(plan, present=0)` | Byte liberi necessari, margine compreso |
| `create(plan, *, resume, overwrite, discard_partial, buffer_size, memory_limit, write_sha256, write_manifest, control, on_event, progress_interval, checkpoint_interval, max_gap)` | `CreateResult` dopo verifica e pubblicazione |
| `verify(path, *, manifest, buffer_size, memory_limit, control, on_event, progress_interval)` | `VerifyResult` con hash calcolati, stati e avvisi |
| `extract(path, output_dir, *, overwrite, resume, dry_run, buffer_size, memory_limit, control, on_event, progress_interval)` | `ExtractResult` |
| `load_manifest(path)`, `parse_manifest(data)`, `dump_manifest(rows)` | Lettura e scrittura dei manifest |
| `Container(path, *, max_metadata)` | Reader validato; `entries`, `warnings`, `chunks(entry, buffer)` |

`max_gap` limita il tempo attribuito a un singolo passo. Serve a chi sospende
l'intero processo dall'esterno, come fa fitunpack con SIGSTOP.

## Pausa e annullamento

```python
control = pfs0tool.Control()
# From another thread or a signal handler:
control.pause()
control.resume()
control.cancel()
```

Le richieste hanno effetto al confine di un buffer. `cancel()` fa sollevare
`Cancelled` dopo il salvataggio del checkpoint.

## Errori

Tutti derivano da `Pfs0Error`. Gli altri errori di I/O restano `OSError`.

| Eccezione | Causa |
| --- | --- |
| `UsageError` | Parametri incompatibili o fuori intervallo |
| `FormatError` | Struttura PFS0 non valida |
| `SourceError` | Sorgente non ammessa, mancante o modificata durante la copia |
| `ManifestError` | Manifest non valido |
| `VerificationError` | Dimensione o hash diversi |
| `ResourceError` | Spazio, limite del filesystem o memoria insufficienti |
| `StateError` | Destinazione esistente, dati parziali o lock |
| `Cancelled` | Annullamento richiesto |

## Eventi

`on_event` riceve dizionari serializzabili in JSON, nel thread dell'operazione.
Un'eccezione sollevata dalla callback interrompe l'operazione.

- `state`: campi `operation` e `state`.
- `message`: una nota leggibile, per esempio dati parziali danneggiati.
- `progress`: i campi seguenti.

| Campo | Significato |
| --- | --- |
| `phase` | `checking`, `writing`, `verifying` o `extracting` |
| `phase_percent`, `bytes_processed`, `bytes_total` | Fase corrente |
| `overall_percent`, `overall_bytes_processed`, `overall_bytes_total` | Tutti i passaggi previsti sui payload |
| `files_completed`, `files_total`, `current_file`, `current_file_percent` | Avanzamento per file |
| `speed_bytes_per_second` | Media degli ultimi 5 secondi, `null` se non ancora nota |
| `average_speed_bytes_per_second` | Media della fase |
| `elapsed_seconds` | Tempo attivo, pause escluse |
| `eta_seconds`, `overall_eta_seconds` | `null` in pausa o senza velocità. La seconda suppone la stessa velocità per le fasi successive |
| `paused`, `state`, `operation`, `schema_version` | Contesto |

`bytes_processed` comprende i byte già confermati da un'esecuzione precedente.
In `extracting` ogni payload conta due volte, per la copia e per la rilettura.

Sequenza di stati di `create` senza interruzioni: `PLAN_COMPLETED`, `WRITING`,
`WRITE_COMPLETED`, `VERIFYING_STRUCTURE`, `STRUCTURE_VERIFIED`,
`VERIFYING_PAYLOADS`, `PAYLOADS_VERIFIED`, `PUBLISHING`, `COMPLETED`, `VERIFIED`.
Possono comparire anche `PREFLIGHT_FAILED`, `PAUSED` e `RESUMED`. `FAILED` e
`INTERRUPTED` sono emessi dalla CLI; nell'API corrispondono alle eccezioni.

## Checkpoint

Ogni 5 secondi, e a ogni pausa o annullamento, il file `.part` viene
sincronizzato su disco, poi il checkpoint viene sostituito in modo atomico. Il
resume richiede sorgenti, ordine e manifest identici, rilegge tutti i byte
confermati, ne confronta gli SHA-256 e riparte dall'ultimo punto valido. I byte
successivi vengono scartati.

## Moduli

| Modulo | Contenuto |
| --- | --- |
| `layout` | Offset e serializzazione dell'header |
| `reader` | Parser, senza codice in comune con `layout` |
| `plan`, `manifest` | Selezione delle sorgenti |
| `writer`, `verification`, `extraction` | Operazioni |
| `lifecycle` | Pausa, lock, checkpoint |
| `progress`, `render` | Eventi e loro rappresentazione |
| `resources` | Buffer, memoria e spazio |
| `cli` | Comando `pfs0-tool` |

L'adapter è `fitunpack/pfs0_export.py`.
