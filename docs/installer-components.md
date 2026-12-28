# Componenti degli installer e sostituti nativi

Rilevazione del 2026-12-16. Tutte le prove usano dati sintetici o file pubblici
ufficiali. Nessun repack è stato aperto e nessun binario Windows è stato eseguito.

## Comandi

```bash
fitunpack CARTELLA --inspect-installer          # file, hash, versione, importazioni
fitunpack setup.exe --component-report          # identità e sostituti Linux
fitunpack --backend-report                      # decoder installati e piattaforme
fitunpack setup.exe --component-report --report-json rapporto.json   # "-" = solo JSON
```

innoextract estrae in una cartella temporanea. I file non sono eseguiti né
caricati, nessuna password viene provata e un rapporto esistente non viene
sovrascritto. Oltre 256 MiB per file o 2 GiB in totale un file è solo elencato
(`NOT_INSPECTED`).

## Identità

| Prova | Significato |
| --- | --- |
| `SHA256` | Il file è nel registro. Solo in questo caso si riportano versione e validazione |
| `DECLARED_PRODUCT` | Il file dichiara quel prodotto. Candidato, `NOT_VALIDATED` |
| `FILENAME_ONLY` | Coincide solo il nome. Candidato, `NOT_VALIDATED` |

La firma digitale è segnalata come presente, non verificata. Nessun rapporto
modifica la scelta automatica dei decoder.

## Registro

[components.json](../fitunpack/_native/components.json) contiene 25 famiglie e 78
file noti. Di questi, 75 vengono dai rilasci ufficiali di XTool (0.6.6-0.7.9), Precomp
(0.4.4-0.4.7) e ytool (0.9.9q), con link e SHA-256 dell'archivio. Gli altri 3 sono i
file già fissati dai worker nativi. Per rigenerarli:
`python3 native/update_components.py CARTELLA_RILASCI`.

Le librerie incluse in un altro progetto non hanno una revisione sorgente nota:
`upstream_revision` resta vuoto.

## Sostituti per famiglia

| Componente | Sorgente pubblico | Decoder Linux | Stato |
| --- | --- | --- | --- |
| FreeArc | mirror/freearc `71f3ab3` | farc, `fitunpack-freearc` | Validato su dati sintetici |
| XTool | Fino alla 0.7.9, MIT, Delphi | farc | Parziale: XTL0 sintetico, 0.9 solo letterali |
| Reflate | Nessuno | farc, recon | Validato con l'encoder ufficiale |
| preflate 0.3.5 | Sì, Apache-2.0 | farc, recon | Validato su dati sintetici |
| Precomp | Sì, Apache-2.0 | farc, recon | Solo PCF 0.4.8 non compresso |
| SREP, HDiffPatch | Sì | Strumenti nativi | Validati su dati reali |
| LOLZ, Razor | Nessuno | farc, worker con SHA-256 fissato | Validati su dati reali |
| ytool | Sì | Build Linux ufficiale, non integrata | Formato diverso da XTool |
| LZO, FLAC, Fast LZMA2, 7-Zip | Sì | Non integrati | Nessuna fixture |
| Oodle, jojpeg | No | Nessuno | Non supportati |

## fitunpack-freearc

[freearc.cpp](../fitunpack/_native/freearc.cpp) usa la libreria originale di
FreeArc compilata per Linux. Aggiunge GRZip, LZP e Dict, che farc non decodifica, e
offre un secondo decoder per LZMA, Tornado, REP, MM, BCJ e 4x4.

```bash
git clone https://github.com/mirror/freearc.git
native/build-freearc.sh freearc ~/.local/bin/fitunpack-freearc
CXX=aarch64-linux-gnu-g++ native/build-freearc.sh freearc fitunpack-freearc-arm64
```

Le licenze nei sorgenti sono miste (GPL per Tornado, spesso non dichiarate). Né i
sorgenti né il binario sono distribuiti.

### Metodi

File ricostruiti esattamente da flussi dell'encoder originale a 32 bit.

| Metodo | `fitunpack-freearc` | farc `3ab222b` |
| --- | --- | --- |
| `lzma`, `tor`, `rep`, `mm`, `exe` | Sì | Sì |
| `grzip`, `lzp`, `dict` | Sì | Nessun decoder |
| `ppmd` | No: il codice presuppone puntatori a 32 bit | Sì |
| `4x4` | Con i metodi sopra | Con i metodi sopra |
| `tta` | No: errori su audio reale a 64 bit | Nessun decoder |
| `lz4` | No: blocchi incompatibili con liblz4 | Nessun decoder |

Questi metodi sono `SYNTHETICALLY_VALIDATED`: `--auto` non li sceglie, si usano con
`--native` o `--farc`. Per la promozione serve un archivio reale completo e
autorizzato.

Unica modifica ai sorgenti: GRZip allocava una tabella di puntatori con la
dimensione di interi a 32 bit. La correzione avviene su una copia temporanea ed è
verificata contro l'originale non modificato a 32 bit.

### Input malformati

Con 1.680 flussi alterati il codice originale andava in crash (GRZip, REP) o si
bloccava (4x4). Il worker decodifica in un processo figlio che non può aprire file,
avviare programmi o usare la rete, con memoria limitata a 4 GiB e arresto dopo 300
secondi senza attività. Negli stessi test ogni errore diventa un codice di uscita e
l'output parziale viene eliminato.

LZP, Dict, REP, MM e BCJ non hanno controlli interni: un flusso alterato può dare
dati errati con esito positivo. Li intercetta il CRC di FreeArc prima della
pubblicazione.

## Reflate

I documenti precedenti affermavano che non esistesse un encoder pubblico. **Non è
corretto**: i rilasci ufficiali di XTool 0.6.9-0.7.9 contengono `raw2hif_dll.dll`,
solo come binario Windows senza sorgente.

`hif2raw` di farc è quindi verificabile con dati propri, ma la prova **è stata
eseguita** con [XTool ufficiale](codec-resolution.md#stream-di-xtool-ufficiale) e i byte
coincidono. Manca un archivio reale completo. Reflate e preflate hanno
metadati diversi e non sono intercambiabili.

## ARM64

| Decoder | Risultato |
| --- | --- |
| `fitunpack-freearc` | Fixture e test di errore superati |
| farc, `fitunpack-recon` | 282 test superati |

Esecuzione con QEMU user-mode, nessun hardware ARM64. Il filtro delle chiamate di
sistema non è verificabile in emulazione ed era disattivato. I worker LOLZ e Razor con
helper Windows restano solo x86-64.

## Benchmark

32 MiB sintetici, migliore di tre esecuzioni, 4 CPU, WSL2. farc include il CRC.
[Script](../benchmarks/freearc_bench.py).

| Metodo | Worker MiB/s | RAM MiB | farc MiB/s | RAM MiB |
| --- | ---: | ---: | ---: | ---: |
| `lzma:8mb:max` | 63 | 9 | 37 | 23 |
| `ppmd:8:48mb` | - | - | 7 | 59 |
| `grzip` | 5 | 70 | - | - |
| `tor:5` | 142 | 17 | 72 | 28 |
| `dict` | 259 | 46 | - | - |
| `mm:2*16` | 734 | 1 | 701 | 16 |
| `exe` | 746 | 1 | 666 | 16 |
| `4x4:b4mb:lzma:4mb` | 43 | 17 | 61 | 52 |
| `4x4:b4mb:grzip` | 6 | 24 | - | - |

LZP e REP non trovavano ripetizioni in questi dati: i loro tempi misurano solo la
copia e sono omessi.

## Fixture e test

[tests/freearc_fixtures](../tests/freearc_fixtures) contiene 36 flussi (circa 450 KB).
Il generatore rifiuta i casi in cui il codec copia soltanto l'ingresso.

```bash
FITUNPACK_TEST_FREEARC=/percorso/fitunpack-freearc \
FITUNPACK_TEST_INSTALLER=/percorso/innosetup-6.0.5.exe \
FITUNPACK_TEST_FARC=~/.local/bin/farc \
  python3 -m pytest -q tests/test_freearc_worker.py tests/test_components.py
```

Per rigenerarle serve l'encoder a 32 bit: `FREEARC_32BIT=1` e un compilatore con
`-m32` in `CXX`, opzione `--encoder`, senza le righe dello script che correggono
GRZip. Poi `python3 -m tests.freearc_fixtures.generate ENCODER`.

## Limiti residui

- innoextract 1.9 legge Inno Setup fino alla 6.0.5. Con un formato più recente il
  rapporto indica la versione trovata e si ferma.
- I programmi contenuti negli archivi `fg-*.bin` non sono ispezionati.
- XTool 0.9: nessun sorgente pubblico, codec 0 senza decoder.
- `ktsr`, archivi cifrati e componenti proprietari restano non supportati.
