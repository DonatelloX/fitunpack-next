# pfs0-tool: uso, installazione e rollback

`pfs0-tool` crea, ispeziona, verifica ed estrae contenitori PFS0/NSP. Tratta i
payload come byte opachi: non li decifra, non li interpreta e non li modifica.
L'estensione `.nsp` non garantisce che il contenuto sia completo o installabile.

Vedi anche l'[API Python](pfs0-api.md) e
[validazione, limiti e compatibilità](pfs0-validation.md).

## Comandi

```bash
pfs0-tool create --input-dir DIR --output FILE.pfs0
pfs0-tool create --input A.bin --input B.bin --output FILE.pfs0
pfs0-tool create --manifest manifest.json --output FILE.pfs0
pfs0-tool create --input-dir DIR --include "*.nca" --output FILE.nsp
pfs0-tool info FILE.pfs0
pfs0-tool list FILE.pfs0
pfs0-tool verify FILE.pfs0 [--manifest manifest.json]
pfs0-tool extract FILE.pfs0 --output-dir DIR
```

### Selezione dei file (`create`)

| Opzione | Effetto |
| --- | --- |
| `--input-dir PATH` | File della directory, ordinati per i byte del nome |
| `--input PATH` | File singolo, ripetibile; mantiene l'ordine indicato |
| `--manifest PATH` | File elencati nel manifest, nel suo ordine |
| `--base-dir PATH` | Base dei percorsi del manifest (predefinita: la sua directory) |
| `--include`, `--exclude PATTERN` | Filtri sul nome o sul percorso relativo, ripetibili, solo con `--input-dir` |
| `--recursive` | Scende nelle sottodirectory. PFS0 non ha directory: nel contenitore resta solo il nome del file, e due nomi uguali sono un errore |
| `--symlinks reject\|follow` | Predefinito: un link simbolico è un errore |

Le tre sorgenti si escludono a vicenda. L'output e i suoi file di servizio non
entrano mai nella selezione. Sono rifiutati nomi duplicati o diversi solo per
maiuscole, separatori di percorso, caratteri di controllo e nomi oltre 255 byte.

### Scrittura

| Opzione | Effetto |
| --- | --- |
| `--dry-run` | Mostra il piano e controlla spazio e destinazione, senza scrivere |
| `--resume` | Continua dal checkpoint, se esiste |
| `--discard-partial` | Cancella i dati parziali e ricomincia (solo `create`) |
| `--overwrite` | Sostituisce la destinazione esistente, solo alla fine |
| `--write-sha256` | Scrive `FILE.sha256`, leggibile da `sha256sum -c` |
| `--write-manifest` | Scrive `FILE.manifest.json` con dimensioni e SHA-256 |
| `--buffer-size SIZE` | Da 256KiB a 64MiB, predefinito 8MiB. `K`, `M` e `G` sono potenze di 1024 |
| `--memory-limit SIZE` | Riduce il buffer per restare nel limite; se non basta, termina con un errore |

Durante la creazione esistono `FILE.part`, `FILE.checkpoint.json` e
`FILE.lock`. Il nome definitivo compare solo dopo la scrittura, la rilettura e il
confronto degli hash.

`extract --resume` mantiene i file il cui contenuto coincide già con il
contenitore. Un file diverso è un errore, a meno di `--overwrite`.

### Avanzamento e output

I risultati vanno su stdout; avanzamento ed errori su stderr.

| `--progress` | Formato |
| --- | --- |
| `auto` | `bar` su un terminale, altrimenti `plain`; nessuno con `--json` o `--quiet` |
| `bar`, `compact` | Blocco o riga aggiornati sul posto; senza terminale diventano `plain` |
| `plain` | Una riga ogni 5 secondi, senza sequenze ANSI |
| `json` | Un evento JSON per riga, e nient'altro, su stderr |
| `none` | Nessun avanzamento |

`--progress-interval MS` cambia la frequenza. `--json` stampa il risultato come un
solo oggetto JSON. `--verbose` aggiunge offset ed elenchi, `--quiet` lascia solo
gli errori. La percentuale complessiva conta scrittura e verifica, e arriva a 100
solo dopo la pubblicazione.

### Pausa e annullamento

Con `--interactive-pause`, **P** sospende e riprende al confine di un buffer. Il
tempo di pausa non entra in velocità ed ETA. **Ctrl+C**, SIGTERM e SIGHUP salvano
un checkpoint ed escono; un secondo Ctrl+C esce subito, e il resume parte
dall'ultimo checkpoint già scritto.

### Codici di uscita

| Codice | Significato |
| ---: | --- |
| 0 | Riuscito |
| 1 | Contenitore o manifest non valido, oppure hash diversi |
| 2 | Uso non corretto |
| 3 | Operazione non riuscita: sorgenti, spazio, destinazione esistente, lock, I/O |
| 129, 130, 143 | Interrotto da SIGHUP, Ctrl+C o SIGTERM |

## Manifest

```json
{
  "schema_version": 1,
  "format": "pfs0",
  "files": [
    {"source": "dati/file1.bin", "name": "file1.bin", "size": 1048576, "sha256": "<64 cifre esadecimali>"}
  ]
}
```

`source` è relativo alla base e non può contenere `..` né essere assoluto.
`name`, `size` e `sha256` sono facoltativi; i valori presenti vengono controllati.
Una chiave sconosciuta è un errore, così un refuso non disattiva un controllo.

| Stato | Quando viene dichiarato |
| --- | --- |
| `STRUCTURAL_INTEGRITY_VERIFIED` | Header, nomi, offset, limiti e assenza di sovrapposizioni corretti |
| `PAYLOAD_INTEGRITY_VERIFIED` | In creazione: rilettura uguale ai byte copiati. In verifica: tutti gli SHA-256 uguali al manifest |
| `SOURCE_MANIFEST_VERIFIED` | Manifest fornito con dimensione e SHA-256 per ogni file |

L'autenticità del contenuto non viene mai verificata.

## Uso da fitunpack-next

```bash
fitunpack-next /percorso/input --auto --export-nsp -o /percorso/output
```

Dopo un'estrazione riuscita (o `--postprocess-only`) i file scelti vengono
impacchettati senza modifiche in `<output>/<nome output>.nsp`.

| Opzione | Effetto |
| --- | --- |
| `--export-source SUBDIR` | Sottodirectory dell'output da impacchettare |
| `--export-include PATTERN` | Nomi da includere, predefinito `*.nca` |
| `--export-manifest FILE` | Selezione esplicita, relativa all'output |
| `--export-output FILE` | Percorso del contenitore |
| `--export-overwrite` | Sostituisce un contenitore esistente |

Senza `--export-source`, se più directory contengono file corrispondenti, il
comando le elenca e si ferma: non sceglie da solo. Un'esportazione interrotta
riprende ripetendo lo stesso comando.

## Installazione

Serve Python 3.9 o successivo, senza altre dipendenze.

**Dal checkout, senza installare:** `python3 -m pfs0tool --help`.

**File singolo, indipendente da fitunpack:**

```bash
cd "$HOME/fitunpack"
stage="$(mktemp -d)"
cp -r pfs0tool "$stage/"
python3 -m zipapp "$stage" -m "pfs0tool.cli:main" -p "/usr/bin/env python3" -o pfs0-tool.pyz
./pfs0-tool.pyz --version
```

**Con fitunpack-next:** la wheel del repository contiene anche `pfs0tool` e il
comando `pfs0-tool`. Seguire la [procedura di release](release.md), con due
accortezze:

1. Assegnare prima un nuovo numero di versione in `pyproject.toml`. La release
   extended.6 già installata non contiene `pfs0tool`, e due build diverse con lo
   stesso numero non sarebbero distinguibili.
2. Dopo lo spostamento di `fitunpack-next`, aggiungere il secondo link:

```bash
ln -s "$release_dir/bin/pfs0-tool" "$HOME/.local/bin/.pfs0-tool.new"
mv -Tf "$HOME/.local/bin/.pfs0-tool.new" "$HOME/.local/bin/pfs0-tool"
pfs0-tool --version
```

## Rollback

Riportare `fitunpack-next` all'ambiente precedente come descritto nella
[procedura di release](release.md), poi rimuovere il solo link `pfs0-tool`:

```bash
rm "$HOME/.local/bin/pfs0-tool"
```

La release precedente non conosce `--export-nsp`, ma legge normalmente gli
output. I contenitori già pubblicati restano validi. Prima del rollback conviene
completare o eliminare le creazioni interrotte: i file `.part` e
`.checkpoint.json` sono usati solo da `pfs0-tool`.
