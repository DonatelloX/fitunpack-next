# Risoluzione dei codec: xt, Reflate, xt2u, ktsr

Analisi del 2026-12-16.

## Esito

- **xt2u**: farc leggeva correttamente gli stream zlib della sola XTool 0.7.9. Con
  `packaging/farc/xtl0-generations.patch` legge anche le versioni 0.4-0.7.3.
  Confermato su stream scritti da XTool ufficiale 0.6.6-0.7.9.
- **Reflate**: validato con l'encoder ufficiale. I byte ricostruiti sono identici.
- **xt codec 0**: bloccato. Il nome è probabile, il formato dei dati no.
- **ktsr**: resta `UNSUPPORTED`.

Nessuno di questi metodi entra in `--auto`.

## Generazioni di XTL0

Fonte: [sorgente ufficiale di XTool](https://github.com/Razor12911/xtool) (MIT),
`PrecompMain.pas`, `PrecompZLib.pas` e `PrecompLZ4.pas` di ogni commit di versione.

| XTool | GUID | Risorse per chunk | Dimensione dei blocchi vuoti | Opzioni |
| --- | --- | --- | --- | --- |
| 0.4-0.5.3 | sì | no | no | codec 5 bit, livello dal bit 5, finestra dal bit 12 |
| 0.6.1-0.6.9 | no | no | no | come sopra |
| 0.7.0-0.7.3 | no | sì | sì | come sopra |
| 0.7.9 | no | sì | sì | codec 3 bit, livello dal bit 3, finestra dal bit 10 |

Il contenitore non registra la versione. La patch la ricava così:

- **Framing**: legge le prime intestazioni e controlla che le dimensioni siano coerenti.
- **Opzioni zlib**: i bit oltre il 13 sono usati solo dal layout a 5 bit.
- **Casi ambigui**: prova entrambi i layout e accetta solo la dimensione esatta.

Il CRC FreeArc resta il controllo finale.

La fixture `xtl0-guid` precedente usava le opzioni della 0.7.9, quindi confermava
l'errore. È stata corretta. Con i nuovi test farc stabile falliva 52 casi su 76.

**Limiti.** Non coperti: 0.6.0 (manca il byte di compressione), stream deduplicati
prima della 0.7.9, opzioni Zstandard e LZ4F a 5 bit (implementate, senza test).
Le versioni 0.4-0.5.3 sono provate solo su contenitori scritti da questo progetto,
perché non ne esistono release ufficiali.

## Stream di XTool ufficiale

Sette release (0.6.6, 0.6.7, 0.6.9, 0.7.0, 0.7.3, 0.7.9 e hotfix) hanno codificato un file
creato da questo progetto, sotto Wine isolato e senza rete. I metodi sono zlib, reflate,
preflate, zlib+reflate e zlib+reflate annidato: 35 stream, tutti ricostruiti anche da XTool.

| Decoder | Stream ricostruiti, byte e CRC |
| --- | --- |
| farc con la patch | 35 su 35 |
| farc stabile | 12 su 35: tutti quelli 0.7.9, e preflate 0.7.0 e 0.7.3 |
| `fitunpack-recon` 0.3.0 | 12 su 35, gli stessi |

I 16 stream distinti utili sono in [tests/xtool_official](../tests/xtool_official/README.md).
I test non richiedono Wine né XTool. Con `--dedup` le versioni 0.6 hanno prodotto file
troncati, illeggibili anche da XTool. Dalla 0.7.0 il risultato è uguale a quello senza
l'opzione. La deduplicazione resta quindi senza prova.

## farc locale e upstream

`main` è ancora `3ab222b` (2026-12-11), uguale alla baseline. Ultima release: 1.3.0
del 2026-12-09, precedente alla baseline. Un solo branch, nessuna issue o pull request.

| Funzionalità | Baseline locale | Upstream | Evidenza | Azione |
| --- | --- | --- | --- | --- |
| XTool 0.9 framing | Presente | Identico | `xt09.rs`, ricavato da dati reali secondo gli autori | Nessuna |
| Literal records | Presenti | Identico | Nostri test, byte e CRC | Nessuna |
| Codec 0 | Assente | Assente | `restore_part` accetta solo il codec 1 | Bloccato |
| Codec 1 | Presente | Identico | Dati Reflate ufficiali | Nessuna |
| Reflate | Presente | Identico | Encoder ufficiale | Nessuna |
| hif2raw | Port Rust | Identico | Encoder ufficiale | Nessuna |
| xt2u | Solo opzioni 0.7.9 | Identico | 52 test falliti su 76 | Patch locale |
| Validazione CRC | Presente | Identico | Nostri test su troncamenti e alterazioni | Nessuna |

La documentazione pubblica è quindi corretta per framing e codec 1, ma non dice che
il codec 0 manca né che le versioni XTL0 precedenti sono lette male.

## Implementazioni pubbliche

| Progetto | Licenza | Formato | Decoder | Encoder | Uso qui |
| --- | --- | --- | --- | --- | --- |
| [farc](https://github.com/Enn3Developer/farc) | MIT/Apache-2.0 | XTL0, xt09 | Sì | No | Backend |
| [XTool](https://github.com/Razor12911/xtool) | MIT, DLL Reflate chiuse | XTL0 | Sì | Sì, Windows | Specifica del formato |
| [ytool](https://github.com/YadeWira/ytool) | MIT | XTP1/XTP2 | Sì | Sì, Linux | Nessuno: contenitore diverso, Reflate rimosso |
| [preflate](https://github.com/deus-libri/preflate) | Apache-2.0 | Diff preflate 0.3.5 | Sì | Sì | Già coperto da farc |
| [preflate-rs](https://github.com/microsoft/preflate-rs) | Apache-2.0 | Proprio | Sì | Sì | Già in `fitunpack-recon` |
| [precomp-cpp](https://github.com/schnaader/precomp-cpp) | Apache-2.0 | PCF | Sì | Sì | Già coperto |

Reflate, preflate e Precomp non sono intercambiabili: i dati ausiliari sono diversi.

## Reflate

| Aspetto | Stato |
| --- | --- |
| Implementazione disponibile | Sì, `farc_core::codecs::reflate` |
| Compatibilità teorica | Sì: XTool passa a `hif2raw` gli stessi dati (livello, HIF, testo) |
| Compatibilità sperimentale | Verificata e ripetibile |
| Validazione indipendente | Sì, encoder ufficiale `raw2hif_dll.dll` |
| Idoneità ad `--auto` | No |

Le release ufficiali di XTool 0.6.6-0.7.9 contengono `raw2hif_dll.dll`, l'encoder.
Le fixture nascono da `xtool.exe precomp -mreflate in.bin out.xtl`, con le DLL accanto
a `xtool.exe`. Wine è servito solo per crearle.

Gli stessi dati, inseriti in un contenitore xt09, sono ricostruiti anche dal codec 1 di
`xt`. Quel contenitore segue la descrizione di farc: nessun programma pubblico lo scrive,
quindi manca la prova su uno reale.

## xt codec 0: cosa manca

In tutte le versioni pubbliche di XTool la tabella è 0 zlib, 1 reflate, 2 preflate.
Nel contenitore 0.9 il codec 1 è effettivamente Reflate, quindi zlib è plausibile. Mancano:

- la struttura dei dati del record: nel codec 1 la dimensione originale è in
  un'intestazione, per il codec 0 non si sa;
- il significato del byte `level`: livello semplice, oppure livello e memoria;
- la finestra zlib, che il record non sembra contenere;
- un campione autorizzato con il risultato atteso.

Con queste informazioni il backend `zlib` di `fitunpack-recon` sarebbe riutilizzabile.
Il repack Pokopia non è stato usato come fonte: non risulta un campione autorizzato.

## ktsr

KTSR è un contenitore audio proprietario di Koei Tecmo, documentato da
[vgmstream](https://github.com/vgmstream/vgmstream/blob/master/src/meta/ktsr.c) e da
[pokopia-data-formats](https://github.com/BananaSoviet/pokopia-data-formats/blob/main/docs/AUDIO.md)
(CC BY-SA 4.0). Le due fonti descrivono i nomi offuscati, non la trasformazione con
chiavi applicata dal metodo. Nessuna implementazione autorizzata trovata, quindi
nessun decoder. Lo scopo di protezione non è accertato.

## Criteri di accettazione

| Requisito | xt codec 0 | xt codec 1 | xt2u | ktsr |
| --- | --- | --- | --- | --- |
| Formato identificato | BLOCKED | IMPLEMENTED | IMPLEMENTED | UNSUPPORTED |
| Specifica disponibile | BLOCKED | IMPLEMENTED (codice farc) | IMPLEMENTED (sorgente XTool) | UNSUPPORTED |
| Framing validato | SYNTHETICALLY_VALIDATED | SYNTHETICALLY_VALIDATED | SYNTHETICALLY_VALIDATED | UNSUPPORTED |
| Record identificati | IMPLEMENTED | IMPLEMENTED | SYNTHETICALLY_VALIDATED | UNSUPPORTED |
| Decoder disponibile | NOT_IMPLEMENTED | INDEPENDENTLY_VALIDATED | INDEPENDENTLY_VALIDATED | UNSUPPORTED |
| Backend integrato | NOT_IMPLEMENTED | IMPLEMENTED | IMPLEMENTED (farc con patch) | UNSUPPORTED |
| Fixture indipendenti | BLOCKED | INDEPENDENTLY_VALIDATED (dati), BLOCKED (contenitore) | INDEPENDENTLY_VALIDATED | UNSUPPORTED |
| Ricostruzione byte-exact | NOT_IMPLEMENTED | INDEPENDENTLY_VALIDATED | INDEPENDENTLY_VALIDATED | UNSUPPORTED |
| CRC verificato | NOT_IMPLEMENTED | SYNTHETICALLY_VALIDATED | SYNTHETICALLY_VALIDATED | UNSUPPORTED |
| Campione autorizzato validato | BLOCKED | BLOCKED | BLOCKED | UNSUPPORTED |
| Idoneità a `--auto` | No | No | No | No |

## Catene e backend esterni

Un test decodifica `xt2u+xt2u` con tutte le 16 coppie di generazioni: ogni stadio
riconosce la propria. `ktsr+xt2u` resta escluso perché uno stadio non è supportato.

Il registro esistente (`fitunpack.backends`) basta per un decoder autorizzato.
Non ne è stato trovato nessuno da registrare.

## Installazione e rollback

La build con la patch è in `~/.local/libexec/fitunpack-next/farc-3ab222b-xtl0.2`,
accanto a quella stabile. I launcher non sono cambiati. Per usarla:

```bash
FITUNPACK_FARC=~/.local/libexec/fitunpack-next/farc-3ab222b-xtl0.2/farc \
  fitunpack CARTELLA --farc -o DESTINAZIONE
```

Per tornare indietro basta togliere la variabile. Il digest è riconosciuto solo dalle
versioni di fitunpack che includono questa modifica.

## Bozza per gli autori di farc

Non inviata.

> **XTL0 streams written by XTool 0.4 to 0.7.3 are restored with the wrong options**
>
> `restore_zlib_raw` and `restore_reflate` read the 3-bit codec layout that XTool
> introduced in 0.7.9 (`SetBits(SI.Option, ..., 3, 7)`). Commits 098e8c48 to 30ce6f00 of
> Razor12911/xtool use 5 bits for the codec, 7 for the level from bit 5 and 3 for the
> window from bit 12. Releases 0.6.1 to 0.6.9 also have no chunk resource tables and no
> block size for empty chunks. A patch with tests is available.
>
> One question about `xt09.rs`: have you seen records with codec 0? If so, what is the
> layout of their data, and what does the level byte hold?
