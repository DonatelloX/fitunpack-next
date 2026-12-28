# Famiglie XTool

## Caso xt3u

**Causa di `UNKNOWN_FORMAT`: solo la registrazione, in due punti di fitunpack.**

1. `CODECS` conosceva `xt2u` ma nessuna regola per i nomi affini. farc instrada già
   ogni `xt2*`, `xt3*`, `xtl*` e `xtool*` al suo decoder XTL0.
2. `external_xtools` non divideva gli elenchi di `arc.ini`
   (`[External compressor:xt3p,xt3u,...]`): l'associazione con `xtool.exe` andava persa.

Il decoder c'era e legge il payload. Nessun decoder nuovo è stato scritto.

### Prova su un archivio reale completo (2026-12-16)

| Misura | Valore |
| --- | --- |
| Catena | `xt3u+srep:m3yf+magic2`, blocco di 1.959.572.666 byte |
| Contenitore | XTL0 senza GUID, metodo `unity:lz4hc:l12` |
| Record | 18.108 in 1876 chunk, tutti LZ4HC (scan completo) |
| Estrazione con farc `3ab222b` | 1292 file, 7,32 GiB, CRC FreeArc tutti corretti |
| Controllo indipendente | 1292 MD5 su 1292 uguali al manifest dell'installer |
| Tempo e memoria | 6 min 21 s con `--threads 2`, picco 4,0 GiB |

Copre i record **LZ4HC** con le opzioni di XTool 0.7.9. Non copre gli altri alias `xt3*`
né gli altri record: con lo stesso nome un altro archivio può contenere Oodle o LZO.

### Prova su archivi ufficiali di prova (2026-12-16)

FreeArc 0.67, XTool e SREP ufficiali hanno scritto 24 archivi completi con alias `xt3u`
da contenuti creati per il progetto: sei metodi, due versioni di XTool, con e senza SREP.
Estrazione con `fitunpack-next`, confronto di ogni file con l'originale:

| Decoder | XTool 0.7.9 | XTool 0.7.3 |
| --- | --- | --- |
| farc stabile `3ab222b` | 12 su 12 | 4 su 12 (solo lz4 e preflate) |
| farc con `xtl0-generations.patch` | 12 su 12 | 12 su 12 |
| `--native`, recon 0.3.0 | 10 su 12 | 4 su 12 |
| `--native`, recon 0.3.1 | 12 su 12 | 4 su 12 |

Gli archivi non riusciti sono stati rifiutati senza pubblicare file. La prova ha trovato:

1. **Metadati FreeArc.** `fitunpack` accettava solo `lzma:mfbt4:d1m` e rifiutava
   `lzma:1mb:normal:bt4:32`, la forma del FreeArc ufficiale. Corretto in `arc.py`.
2. **LZ4HC senza plugin.** XTool 0.7.9 scrive anche l'accelerazione predefinita e il worker
   0.3.0 scambiava il record per il formato vecchio. Corretto in recon 0.3.1.
3. **Correzioni xdelta3.** XTool fino a 0.7.3 le usa al posto di Zstandard. Le legge la
   seconda build del farc modificato (`xtl0.2`) con il decoder VCDIFF già presente in farc.
   Non compaiono nei 24 archivi della tabella.
4. **Opzioni LZ4HC ambigue.** La prima build (`xtl0.1`) provava i due formati e si fermava
   alla prima dimensione uguale: con livelli diversi i byte possono non coincidere. Il CRC
   fermava il risultato. Ora decidono i campi delle opzioni, e la firma della correzione.

Sei archivi piccoli sono in `tests/xt3u_official`. Magic2 non è coperto: manca l'encoder.

### farc locale e upstream (2026-12-16)

| | Commit | Alias `xt2*`/`xt3*` | XTL0 con GUID | `rzwb`, PCF |
| --- | --- | --- | --- | --- |
| Installato | `3ab222b` | Sì | Sì | Sì |
| `main` upstream | `3ab222b` | Sì | Sì | Sì |
| crates.io 1.3.0, tag `v1.3.0` | `8de8343` | Sì | No | No |

Entrambi si presentano come 1.3.0. Installare da crates.io sarebbe un passo indietro.

### Matrice dei record XTL0

`fitunpack-recon xtool-scan` nomina i record senza decodificarli. Gli indici dei codec
dipendono dalla versione di XTool, che lo stream non dichiara: lo scan li accetta solo
se i nomi nel metodo lasciano una sola lettura e se farc li legge allo stesso modo.

| Record | Decoder farc | Evidenza |
| --- | --- | --- |
| lz4hc | Sì | Archivio reale completo |
| zlib, preflate, reflate | Sì | [Stream di XTool ufficiale](codec-resolution.md#stream-di-xtool-ufficiale) |
| lz4 | Sì | Archivi di XTool ufficiale |
| LZ4HC con correzioni Zstandard (0.7.9) | Sì | Archivio di XTool ufficiale |
| LZ4HC con correzioni xdelta3 (fino a 0.7.3) | Solo con la [patch](codec-resolution.md) | Archivio di XTool ufficiale |
| png, lz4f, zstd | Sì | Nessuna fixture locale |
| zstd con correzioni o dimensione di blocco | No: farc ignora quei campi | Rifiutato |
| zlib, lz4hc e reflate con opzioni di XTool fino a 0.7.3 | Solo con la [patch](codec-resolution.md) | La sonda riporta `UNSUPPORTED_VERSION` |
| lzo, oodle, media, gdeflate, crypto | No | `UNSUPPORTED_SUBCODEC` |
| Compressione esterna, corpo SREP | Non validato | Rifiutato |

Limiti dello scan: `lz4` veloce e LZ4HC ai livelli 1-3 non permettono di distinguere il
layout vecchio; XTool 0.6.x senza GUID può risultare un errore di framing. In questi casi
decidono dimensione e CRC.

### Uso

```bash
fitunpack-next CARTELLA --check-compatibility --probe-payload
fitunpack-next CARTELLA --threads 2 -o DESTINAZIONE
```

La selezione automatica può usare farc quando `arc.ini` assegna il metodo a
XTool e farc gestisce gli altri stadi. Il decoder legge i record durante
l'estrazione e controlla i CRC dei file prima di accettare il risultato.

La sonda decodifica in memoria l'inizio del blocco: sull'archivio sopra 1,4 GiB e da 20 s
(macchina libera) a 2 min 14 s (macchina carica). `--native` usa il decoder del worker e accetta anche i nomi che farc non
instrada, se `arc.ini` li assegna a `xtool.exe`. Questa via è provata su fixture sintetiche e sugli archivi ufficiali di prova.

Un worker LOLZ può occupare 512 MiB per l'uscita, più l'ingresso. `--threads` ora limita
anche i pool LOLZ e XTool di farc. Con poca RAM libera la lettura da un disco Windows
(9p) può fallire con `Cannot allocate memory`: riprovare o copiare l'archivio su ext4.

## xt e xt2u

Le [generazioni di XTL0](codec-resolution.md) e lo stato aggiornato dei codec sono in un documento separato.

`xt` e `xt2u` sono nomi scelti in `arc.ini`. Il formato si stabilisce dai
primi byte dopo gli stadi Magic2 e SREP. `classify` in
[xtool_format.py](../fitunpack/_native/xtool_format.py) applica questa tabella.

| Contenitore | Primi byte | Osservato in | Decoder farc |
| --- | --- | --- | --- |
| `xt09`, XTool 0.9 legacy | `u32 0x08000000`, poi numero di record | `xt`, prefisso Pokopia | `xt09.rs`, solo record codec 1 (Reflate) |
| `xtl0-guid`, XTool 0.4/0.5 | `XTL0`, GUID di 16 byte, profondità | `xt2u`, prefisso RPG | `xtool.rs`, percorso `legacy_v05` |
| `xtl0`, versioni successive | `XTL0`, profondità tra 0 e 64 | `xt4mkw1-5` | `xtool.rs` e bridge fitunpack |

Un GUID casuale può sembrare una profondità valida con probabilità di circa
1,5 su 100 milioni. farc usa la stessa distinzione.

## Perché il campione RPG era incompleto

| Misura | Byte |
| --- | ---: |
| Archivio sorgente, dai metadati letti in origine | 3.769.703.260 |
| Blocco compresso dichiarato, da offset 31 | 3.769.703.028 |
| Copia locale in `xt2u-final/input` | 2.220.883.968 |
| Dati del blocco presenti nella copia | 2.220.883.937 (58,9%) |
| Output finale atteso | 6.873.810.640 |
| Ultimo avanzamento del decoder sul sorgente originale | 75.497.472 (1,1%) |
| Blocchi allocati nel file `.nsp` prodotto | 75.759.616 |

- **L'archivio sorgente era completo.** Directory e footer superavano il CRC e
  la somma di offset, blocchi e descrittore raggiunge la dimensione del file.
- **La copia locale è incompleta.** Manca la parte finale, footer compreso.
- **L'output non prova un errore del decoder.** farc prealloca la dimensione
  finale, quindi il file sembra intero ma contiene solo l'1,1% dei dati. Per
  questo l'MD5 non coincideva. Il log finisce senza eventi `completed` o
  `failed`: l'esecuzione è stata interrotta.
- **La causa dell'interruzione è ignota.** Il throughput medio era sceso a
  0,05 MB/s. Il log non distingue tra lettura del disco e decodifica.

Le dimensioni di uscita di Magic2 e SREP non sono dichiarate nell'archivio e il
log non le riporta: per quella prova non sono ricostruibili.

## Controlli aggiunti

- Un archivio con firma valida ma senza footer viene segnalato come copia
  incompleta, con la dimensione presente.
- Ogni stadio nativo registra i byte in ingresso e in uscita. Se l'ultimo stadio
  di un blocco non produce la dimensione dichiarata, l'errore indica lo stadio.
- farc esegue gli stadi in un solo processo: si confrontano dimensioni e CRC
  dei file finali, non dei singoli stadi.

## Implementazioni pubbliche

| Progetto | Revisione | Risultato |
| --- | --- | --- |
| [farc](https://github.com/Enn3Developer/farc) | `3ab222b` | `main` invariato. La documentazione upstream dichiara `xt` verificato su 54,7 GB, senza fixture riproducibili |
| [xtool](https://github.com/Razor12911/xtool) | `9a1d5fa`, 0.7.9 | Formato XTL0 e campi delle opzioni LZ4 |
| [ytool](https://github.com/YadeWira/ytool) | Checkout locale | `unity` cerca i blocchi dei bundle UnityFS e li registra come flussi `lz4` o `lz4hc` |

Il prefisso RPG dichiara un metodo di 15 caratteri che inizia con `unity:l`.
Con `unity` la famiglia probabile è LZ4, mentre le fixture precedenti coprivano
solo zlib. Il resto del nome non è stato letto.

## XTool 0.9: framing o algoritmi

Il blocco riguarda entrambi, in misura diversa per backend.

| Livello | XTool 0.9 (`xt09`) | Stato |
| --- | --- | --- |
| Contenitore | `u32 0x08000000`, chunk fino a un conteggio negativo | Letto da farc, assente nel motore nativo |
| Framing e metadati | Record da 6 byte: codec, livello, dimensione. Poi blocco, intervalli letterali e coda | Letto da farc |
| Algoritmo dei record | Codec 1 Reflate. Codec 0 non identificato | Codec 1 verificato su dati Reflate ufficiali; codec 0 assente |
| Ricostruzione | Reflate riproduce il flusso deflate originale dai dati HIF | Verificata con l'encoder ufficiale di XTool |
| Verifica dell'output | CRC FreeArc dei file, poi MD5 dell'installer | Sempre attiva |

Il repository pubblico di XTool (MIT) è disponibile localmente solo come clone
superficiale della 0.7.9, che usa XTL0. Una ricerca web non ha trovato una
specifica o il sorgente del formato 0.9. ytool dichiara di non leggere i
contenitori di XTool. Precomp usa il contenitore PCF, diverso da entrambi.
Verifica sul repository ufficiale (github.com/Razor12911/xtool, 2026-12-15):
29 commit su `main`, tag `069`, `070`, `073`, `079`, `Latest`, `Older`, `Final`;
le release pubblicano solo gli zip di Windows fino alla 0.7.9 (10/09/2023,
HEAD `9a1d5fa`). Il sorgente scrive solo le intestazioni XTL0/XTL1/XTL2
(`Unit1.pas`, costanti `XTOOL_PRECOMP`, `XTOOL_IODEC`, `XTOOL_EXEC`) e nessuna
versione 0.8 o 0.9; il valore `0x08000000` non compare nel sorgente di XTool. Nessun
encoder pubblico scrive il contenitore `xt09`: la validazione con file propri
e XTool 0.9 è bloccata e `xt` resta PARTIALLY_IMPLEMENTED. Un encoder scritto a partire dal
decoder di farc non sarebbe un'evidenza indipendente.

Il layout `xt09` viene dall'analisi pubblicata nel sorgente di farc
(MIT/Apache-2.0). Senza una fonte per il codec 0 non è stato scritto un decoder.

## Evidenza

[Le fixture](../tests/test_xtool_fixtures.py) sono generate dal test. I byte
attesi vengono da zlib di Python e dalla `liblz4` 1.10.0 di sistema.

| Caso | Stato |
| --- | --- |
| `xt09` con chunk letterali | Verificato, byte e CRC |
| `xt09` con record codec 1 (Reflate) | Dati Reflate ufficiali verificati; nessun contenitore reale |
| `xt09` con record codec 0 | Non supportato, rifiutato senza pubblicare output |
| `xtl0` 0.7.9 con zlib | Verificato, livelli 1-9 |
| XTL0 0.4-0.7.3 con zlib | Verificato solo con farc e `xtl0-generations.patch`, livelli 1-9 |
| `xtl0` e `xtl0-guid` con LZ4 e LZ4HC 4, 9, 12 | Verificato con liblz4 1.10.0 |
| `xtl0` e `xtl0-guid` con preflate | Verificato con diff di preflate 0.3.5 su quattro encoder |
| LZ4 prodotto da altre versioni di liblz4 | Non verificato |
| Archivio reale completo | Assente per entrambi i metodi |

## xt2u su stream grandi

farc `3ab222b`, record zlib sintetici di livello 1, 6 e 9, output identico.
[Script](../benchmarks/xt2u_large.py).

| Contenitore MiB | Output MiB | Tempo s | Picco RSS MiB |
| ---: | ---: | ---: | ---: |
| 96 (`xtl0`) | 15 | 2,6 | 118 |
| 240 (`xtl0`) | 38 | 5,7 | 260 |
| 600 (`xtl0`) | 96 | 21,0 | 259 |
| 600 (`xtl0-guid`) | 96 | 11,4 | 301 |

La memoria non cresce con lo stream. Contenitori oltre 600 MiB non sono stati
provati.

## Informazioni mancanti per xt09

- Codec 0: una specifica o il sorgente di XTool 0.9 che ne definisca algoritmo e
  campi, e almeno un record con il flusso originale.
- Codec 1: record prodotti da XTool 0.9 con contenuti propri e il DEFLATE originale.

La ricerca è un filone separato e non blocca le altre attività.

## Decisione

`xt` e `xt2u` restano **sperimentali**. Il campo `experimental` del registro li
esclude da `--auto`; si possono provare con `--farc`, che verifica comunque i
CRC. Per la promozione servono un archivio completo e autorizzato, i CRC di
tutti i file e un digest finale indipendente. Un archivio creato con contenuti
propri e XTool originale sarebbe adatto.

`ktsr` resta non supportato: richiede una trasformazione con chiavi.
Vedere il [caso Pokopia](pokopia-case.md).
