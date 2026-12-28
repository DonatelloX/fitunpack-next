# PFS0: validazione, compatibilità e limiti

Prove del 15 dicembre 2026 su WSL2 x86-64, 4 CPU, 7,6 GiB di RAM, con soli dati
sintetici. Uso in [pfs0-tool](pfs0-tool.md), interfaccia in [API](pfs0-api.md).

## Riferimenti del formato e riuso

- Descrizione pubblica: [switchbrew, NCA, sezione PFS0](https://switchbrew.org/wiki/NCA).
- Implementazione di confronto: `build_pfs0` di
  [switch-tools](https://github.com/switchbrew/switch-tools) (licenza ISC). La
  tabella dei nomi è allineata a 0x20 byte come in questo strumento.
- Nel repository non c'era codice PFS0 da riusare. Non è stata trovata una
  libreria Python adatta; [nx-archive](https://lib.rs/crates/nx-archive) è in Rust,
  e qui non c'è una toolchain Rust. Perciò il core è in Python senza dipendenze.

## Matrice di compatibilità

| Ambiente | Stato | Evidenza |
| --- | --- | --- |
| WSL2 x86-64, ext4, Python 3.14 | Verificato | Suite completa, payload oltre 4 GiB |
| WSL2 x86-64, NTFS tramite DrvFS | Verificato | Suite PFS0, 1 GiB da ext4 a DrvFS |
| Linux x86-64, Python 3.9 | Verificato in container | Suite PFS0 in `python:3.9-slim`, sul kernel WSL2 |
| Linux ARM64, Python 3.13 | Solo emulato | QEMU user-mode, 79 test. Esclusi i test con sottoprocessi. Nessun hardware ARM64 |
| tmpfs | Verificato | Suite PFS0 e benchmark |
| Linux x86-64 nativo, fuori da WSL2 | Non provato | Compatibilità attesa |
| XFS, Btrfs | Non provati | Compatibilità attesa, stesse chiamate di ext4 |
| exFAT | Non provato | Senza hard link la pubblicazione usa controllo e rinomina, vedi limiti |
| FAT32 | Non provato su disco reale | Limite di 4 GiB rilevato prima della scrittura, con test simulato |
| macOS | Non provato | |
| Windows nativo | Creazione ed estrazione non supportate | Mancano i lock POSIX |

## Copertura dei test

| Requisiti | Test |
| --- | --- |
| T01-T03, T06-T13, T15, T24, T30 | `tests/test_pfs0_core.py`: formato, piano, reader |
| T04, T05 | `test_payload_above_4_gib`, con `PFS0_TEST_LARGE=1` |
| T14, T16-T23, T25, T26 | `tests/test_pfs0_core.py`: alterazioni, spazio, kill, resume, pausa, lock |
| T27-T29 | `tests/test_pfs0_cli.py`: JSON, uscita non TTY, dry-run, pseudo-terminale |
| T30 con strumento esterno | `test_same_bytes_as_build_pfs0`, con `PFS0_TEST_REFERENCE=<binario>` |
| T31 | `tests/test_pfs0_extract.py` |
| T32-T35 | Vedi matrice; T35 coperto dal benchmark ext4 verso DrvFS |
| Adapter | `tests/test_pfs0_export.py` |

`build_pfs0` e questo strumento producono gli stessi byte per 0, 1, 4 e 16 file,
compresi file vuoti. Il riferimento accetta al massimo 16 file.

```bash
curl -O https://raw.githubusercontent.com/switchbrew/switch-tools/master/src/build_pfs0.c
curl -O https://raw.githubusercontent.com/switchbrew/switch-tools/master/src/types.h
gcc -o build_pfs0 build_pfs0.c
PFS0_TEST_REFERENCE="$PWD/build_pfs0" PFS0_TEST_LARGE=1 python3 -m pytest -q tests/test_pfs0_*.py
```

## Benchmark

`benchmarks/pfs0_bench.py` misura ogni esecuzione in un processo separato.

### Buffer, senza il disco

512 MiB su tmpfs, 3 ripetizioni alternate, mediana:

| Buffer | Scrittura MiB/s | Verifica MiB/s | CPU s | Picco RSS MiB |
| ---: | ---: | ---: | ---: | ---: |
| 256 KiB | 234 | 286 | 4,0 | 18 |
| 1 MiB | 269 | 303 | 3,5 | 18 |
| 4 MiB | 255 | 294 | 3,8 | 21 |
| 8 MiB | 275 | 300 | 3,6 | 25 |
| 16 MiB | 263 | 308 | 3,6 | 33 |
| 32 MiB | 276 | 317 | 3,5 | 49 |
| 64 MiB | 278 | 297 | 3,7 | 81 |

Da 1 MiB in su le differenze rientrano nel rumore: il limite è il calcolo di
SHA-256 su una CPU. Il valore predefinito resta 8 MiB, che costa circa 25 MiB di
RAM. Buffer più grandi occupano memoria senza un guadagno misurabile.

### Disco

256 MiB, buffer predefinito, scrittura e verifica comprese, due ripetizioni con
extended.8 ([tutte le misure](io-performance.md)):

| Da → a | Secondi | Letti MiB | Scritti MiB | Picco RSS MiB |
| --- | ---: | ---: | ---: | ---: |
| ext4 → ext4 | 13,4 / 11,5 | 514 | 256 | 29 |
| ext4 → NTFS | 9,7 / 10,5 | 514 | 256 | 29 |
| NTFS → ext4 | 10,5 / 10,9 | 514 | 256 | 29 |
| NTFS → NTFS | 18,4 / 10,5 | 514 | 256 | 29 |

Le prove da 1 GiB su ext4 variano tra 16 e 35 MiB/s in scrittura e tra 31 e 86
MiB/s in verifica senza un andamento legato al buffer. Il disco limita tutto, e
la macchina aveva altri processi attivi: questi numeri non descrivono altri PC.

La verifica rilegge tutto il contenitore: circa metà del lavoro è voluta, e la
percentuale complessiva la conta come seconda passata.

## Limiti noti

- **Autenticità e completezza:** non vengono controllate. Un hash uguale prova
  solo l'identità dei byte.
- **Rilettura dal disco:** prima della verifica si chiede al kernel di scartare la
  cache. Su DrvFS la richiesta può non avere effetto, quindi la rilettura può
  provenire dalla RAM.
- **Pubblicazione senza hard link:** su exFAT, senza `--overwrite`, un altro
  programma che crei lo stesso nome tra il controllo e la rinomina verrebbe
  sovrascritto. Su ext4 e DrvFS questo non può accadere.
- **FAT32 tramite DrvFS:** WSL non espone il tipo reale del disco, quindi il limite
  emerge solo come errore di scrittura.
- **Riavvio del sistema:** provata la terminazione forzata del processo, non la
  perdita di alimentazione. Se l'inode di una sorgente cambia dopo un nuovo
  montaggio, il resume viene rifiutato.
- **Sorgenti modificate:** il controllo usa dimensione, data e inode. Una modifica
  che li conservi tutti non viene rilevata, salvo SHA-256 nel manifest.
- **`--memory-limit`:** è un calcolo preventivo sul buffer, non un limite imposto dal
  sistema operativo.
- **Metadati:** il reader rifiuta header oltre 64 MiB.
- **Non implementati:** preallocazione, calcolo parallelo degli hash, resume della
  sola verifica (ricomincia da capo) e versione Rust, mai misurata.
- **Contenuto `.sha256` con nomi particolari:** il nome è scritto senza escape; i
  caratteri di controllo e la barra inversa sono comunque vietati nei payload, non
  nel nome del contenitore.
