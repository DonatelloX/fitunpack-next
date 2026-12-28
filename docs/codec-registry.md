# Registro dei codec, sicurezza dei percorsi e stati di verifica

## Stati

[status.py](../fitunpack/status.py) definisce le prove disponibili, dalla più
debole: `UNKNOWN_FORMAT`, `RECOGNIZED`, `FRAMING_VALIDATED`, `PARTIALLY_IMPLEMENTED`,
`DECODER_UNAVAILABLE`, `FIXTURE_UNAVAILABLE`, `SYNTHETICALLY_VALIDATED`,
`REAL_SAMPLE_VALIDATED`, `SUPPORTED`, `UNSUPPORTED`. Il pianificatore aggiunge tre
esiti per backend: `SUPPORTED_WITH_PROFILE`, `FRAMING_UNSUPPORTED`,
`MISSING_DEPENDENCY`.

Per i metodi non registrati di una famiglia nota (vedi [sotto](#famiglie-e-alias)):

| Stato | Significato |
| --- | --- |
| `UNKNOWN_FORMAT` | Né il nome né il payload indicano un formato noto |
| `UNKNOWN_ALIAS` | Il nome somiglia a una famiglia, ma nessun decoder lo accetta, oppure `arc.ini` lo assegna a un altro programma |
| `KNOWN_FAMILY_UNVALIDATED` | Un decoder accetta il nome; il payload non è stato letto |
| `UNSUPPORTED_VERSION` | Payload letto: formato noto, versione senza decoder |
| `UNSUPPORTED_SUBCODEC` | Payload letto: alcuni record non hanno un decoder |
| `EXPERIMENTAL` | Payload letto: ogni record visto ha un decoder. Mai selezionato da `--auto` |

`EXPERIMENTAL` descrive un payload esaminato, non un metodo: `xt` è `PARTIALLY_IMPLEMENTED`, `xt2u` è
`SYNTHETICALLY_VALIDATED`. Nessuno dei due è selezionato da `--auto`.

[variants.py](../fitunpack/variants.py) descrive ogni variante e versione con le
sue parti. `fitunpack --codec-report` stampa l'intero registro;
`fitunpack CARTELLA --codec-report` solo i metodi dichiarati dagli archivi.

I programmi contenuti negli installer hanno un registro separato, per SHA-256:
[componenti degli installer](installer-components.md).

## Famiglie e alias

[families.py](../fitunpack/families.py) associa un nome a una famiglia candidata.
Il nome non abilita mai un decoder: un nuovo alias non richiede modifiche al codice,
ma solo il payload ne stabilisce il formato.

1. Il nome è elencato dal backend, coincide con un suo prefisso o è solo simile.
2. `arc.ini` conferma o smentisce: `xt3u` è assegnato a `xtool.exe`, `xt3d9` a
   `rtool.exe`. farc manderebbe entrambi al decoder XTool.
3. `farc --json codecs` e `fitunpack-recon capabilities` dicono se il decoder c'è.
4. `--check-compatibility --probe-payload` decodifica in memoria l'inizio del blocco
   e nomina i record. Non scrive file.
5. `--farc` o `--native` estraggono, con il CRC di ogni file.

Per aggiungere una famiglia basta un `CodecFamily` in `FAMILIES`.

## Classi di trasformazione

`COMPRESSION`, `LOSSLESS_TRANSFORMATION`, `PARAMETERIZED_TRANSFORMATION`,
`CRYPTOGRAPHIC_TRANSFORMATION`, `PROTECTED_TRANSFORMATION`,
`UNKNOWN_TRANSFORMATION`. Una chiave non prova uno scopo protettivo: `ktsr` è
crittografica, non protetta, e resta non supportata.

## Registrare un backend autorizzato

`fitunpack.backends.register(StageBackend(...))` aggiunge un decoder di stadio alla
pipeline nativa senza altre modifiche. Regole:

- licenza obbligatoria; per una trasformazione con chiavi anche l'autorizzazione;
- le trasformazioni protette sono rifiutate;
- un decoder esistente non si sostituisce;
- `--auto` lo usa solo se validato e con le dipendenze presenti.

La registrazione avviene solo da codice: archivi, installer e variabili d'ambiente
non possono caricare decoder.

## Percorsi

| Rischio | Protezione |
| --- | --- |
| Destinazione uguale alla sorgente, o che la contiene | Errore esplicito prima di ogni scrittura, anche attraverso link simbolici |
| Cleanup che elimina un archivio | Un file con lo stesso inode di una sorgente è sempre conservato |
| Voce d'archivio che scrive nei dati di ripresa | I nomi che iniziano con `.fitunpack` sono rifiutati |
| Checkpoint di un'altra elaborazione | `complete.json` e `owner.json` contengono identità e digest della directory dell'archivio |
| `--work-dir` di un'altra destinazione | `owner.json` registra la destinazione; se differisce, errore |
| Esportazione PFS0 di sorgenti o dati di ripresa | Rifiutata, anche come file di destinazione |
| Esportazione di file usati solo dalla ricostruzione | Rifiutata, salvo elenco esplicito in `--export-manifest` |

**Cambiamento per l'utente.** Con un repack in `/mnt/d/Games/<Nome>` la destinazione
predefinita coincide con la sorgente: ora serve `-o`. Le modalità di sola lettura
funzionano ancora. Una sottocartella della sorgente è ammessa.

## Verifica degli archivi

| Messaggio | Significato |
| --- | --- |
| `ARCHIVE_VERIFIED` | Tutti i checksum coincidono |
| `ARCHIVE_VERIFICATION_FAILED` | Almeno un archivio è diverso o manca |
| `ARCHIVE_UNVERIFIED CHECKSUM_MANIFEST_MISSING` | Nessun elenco, o archivi assenti dall'elenco |
| `ARCHIVE_UNVERIFIED CHECKSUM_VERIFICATION_NOT_STARTED` | Elenco presente ma non usato, con il motivo |

| `ARCHIVE_VERIFIED_PREVIOUSLY` | Una verifica precedente vale ancora; ora i file non sono stati riletti |

`--verify-only` è suggerito solo quando un elenco esiste.

Ogni verifica salva una ricevuta in `$XDG_STATE_HOME/fitunpack/receipts`
(predefinito `~/.local/state`), mai accanto agli archivi. Cambiare dimensione, data,
inode, ctime, percorso o elenco dei checksum la annulla. Senza `--reuse-verification`
gli archivi sono sempre riletti; `--verify-only` li rilegge sempre. I risultati negativi
non sono mai riusati e i CRC dei file estratti sono controllati comunque.

| Fase | Codice |
| --- | --- |
| DISCOVERY | `scan`, `plan_jobs` |
| METADATA INSPECTION | `inspect_archive` |
| COMPATIBILITY CHECK, BACKEND PLANNING | `preflight`, `archive_plans` |
| ARCHIVE INTEGRITY VERIFICATION | `verify` |
| EXTRACTION | `extract_native` |
| POSTPROCESSING, FINAL VERIFICATION | `finish_postprocessing` |
| OPTIONAL EXPORT | `export_step` |
