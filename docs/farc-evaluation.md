# Valutazione di farc

> **Documento storico.** Descrive la valutazione iniziale, quando il motore
> nativo era quello predefinito e farc si attivava solo con `--farc`. Oggi il
> default è `--auto`, che dà priorità alla build farc pinned. I sei fallimenti
> HDiff sono stati poi risolti. Stato attuale: [validazione](next-validation.md).

[farc](https://github.com/Enn3Developer/farc) è un progetto MIT OR Apache-2.0.
Il sorgente distingue `farc-core` (parser, pipeline, codec e CRC),
`farc-cls` (plugin esterni opzionali), `farc` (CLI nella directory
`crates/farc-cli`) e `farc-c` (ABI C). Sono stati esaminati il tag
`v1.3.0` (`8de83432b9aba9a7d826611604ad9c2b6fdd98d7`) e il commit
`3ab222bc15e76434c08d64413d7edbf4e957ebc1` di main. Entrambi riportano
`1.3.0`, quindi per le prove conta il commit. L'archivio della release Linux
x86-64 è stato controllato con lo SHA-256 pubblicato da GitHub
`507ba7f090848e36c5ded767de0fed44d3c92c69a8280de40c790aabfcf511bc`.

## Supporto effettivo

- Il tag 1.3.0 riconosce il CRC riflesso FreeArc `0x0895171b` in automatico
  e consente di forzare un polinomio. Il campione reale `rzs` ha prodotto
  150.806.487 byte con CRC per file verificati. La CLI ha richiesto 7,43 s e
  500.296 KiB di RSS. Il motore predefinito ha estratto lo stesso archivio
  in 21,15 s con 239.372 KiB di RSS nel namespace di prova. Sono misure a
  singola esecuzione con filesystem e isolamento diversi.
- La release ha rifiutato il campione reale `rzwb` con codice 4.
  Il successivo commit registra il metodo e implementa anche il framing
  esplicito a 32 bit. Il codice legge il flusso Razor in memoria e
  costruisce anche un buffer di output. La soglia `--ram-limit-mb`
  si applica al buffer storico SREP.
- Il prefisso testuale `xt2*` instrada `xt2u` a XTool. Il decodificatore
  richiede `XTL0` e interpreta l'header effettivo, incluso il campo opzionale
  DupGUID dei formati precedenti. Una fixture con nome `xt2u`, descrittore
  zlib e polinomio personalizzato ha prodotto 54 byte identici al
  riferimento, superando il CRC FreeArc. Una mutazione ha prodotto un errore
  sulla dimensione ripristinata. La prova non identifica il flusso del repack
  che dichiara `xt2u`. L'unica cartella indicata per quel metodo contiene
  `rzwb` e `magic2`.
- Una fixture sintetica `storing` ha verificato il CRC personalizzato
  sia sui metadati sia sui dati. Alterando solo il payload, farc ha
  terminato con un errore CRC. La fixture di integrazione è riproducibile con
  `FITUNPACK_TEST_FARC=/percorso/farc python3 -m pytest -q tests/test_farc.py`.

## Validazione del commit upstream

Il checkout di main non contiene la risorsa standard Brotli
`crates/farc-core/src/codecs/brotli/dictionary.bin` richiesta da
`include_bytes!`. Il build locale ha usato la tabella RFC 7932 esportata
dal pacchetto Ubuntu `libbrotlicommon.so.1`, 122.784 byte con SHA-256
`20e42eb1b511c21806d4d227d07e5dd06877d8ce7b3a817f378f313653f35c70`.
Nessun sorgente Rust è stato patchato e la risorsa non è stata aggiunta
al repository fitunpack. Build offline con Rust 1.100.1,
`cargo build --locked --offline --release -p farc`. SHA-256 dell'ELF
locale `58fd130eac5f9179fbd983e08003872ce2c47d4899f16f4785610652ec1f8f66`.

| Archivio Mario Kart 8 Deluxe | File confrontati byte per byte | Byte finali | Tempo farc | RSS massima |
| --- | ---: | ---: | ---: | ---: |
| fg-02 | 219 | 332150784 | 19,58 s | 959.212 KiB |
| fg-03 | 38 | 216208141 | 11,65 s | 625.940 KiB |
| fg-04 | 18 | 13024670 | 2,31 s | 60.832 KiB |

I tre archivi hanno superato sia i CRC FreeArc con farc sia il confronto
integrale con gli output del bridge. La variante alterata di fg-04 è
stata rifiutata da farc già sul CRC di un chunk Razor. Il comando
`fitunpack --farc` su fg-04 ha passato l'MD5 esterno e ha verificato
dimensioni, percorsi e CRC dei 18 file. Un secondo avvio ha riusato
l'archivio verificato.

La suite upstream su main ha riportato 95 test riusciti, 6 falliti e 4
ignorati nel core. I fallimenti interessano il decoder HDiff e il
post-processing HDiff, con overflow in `codecs/hdiff.rs:582`. Gli altri
crates eseguiti prima del core hanno totalizzato 11 test passati.
La configurazione fitunpack invoca farc con `--no-postprocess` quando
disponibile. Su questa base è possibile sostituire i bridge Windows per
gli archivi verificati tramite `--farc`. Una migrazione di tutti i
profili continuerebbe a richiedere campioni reali e controlli incrociati,
in particolare per `xt2u` e la ricostruzione finale.

## Integrazione

| Percorso | Granularità | Vincoli |
| --- | --- | --- |
| CLI `farc` | Archivio con processo separato | Si può fornire un eseguibile Linux direttamente. Isola crash e output transitorio |
| `farc-core` da Cargo | Codec, blocco o archivio | Richiede un binario Rust di collegamento, commit/lockfile e distribuzione per architettura. È la scelta per preservare la ripresa per stadio sui codec gradualmente sostituiti |
| `farc-c` | Apertura, metadati ed estrazione a livello archivio | Richiede `libfarc` e la gestione del ciclo di vita via ABI. L'header non espone un'operazione diretta per singolo codec o un selettore esplicito del polinomio |
| Binding Python | Dipende dall'API esposta | `ctypes` può usare l'ABI C. PyO3 richiederebbe una nuova estensione e build multipiattaforma. Il decoder entrerebbe nel processo Python |

`fitunpack --farc` sceglie la CLI tramite PATH o `FITUNPACK_FARC`.
fitunpack conserva la verifica MD5, il parsing dei metadati, l'ordinamento dei
job, i profili di ricostruzione e la pubblicazione finale. Passa a farc il
polinomio rilevato e la verifica CRC per file, confronta nomi e dimensioni
dei risultati con la directory FreeArc e pubblica il risultato solo dopo
successo. Il worker usa una directory temporanea, impedisce la
sovrascrittura dei file e rimuove le variabili `FARC_*` che potrebbero
attivare plugin o worker esterni. Sulle versioni che offrono
`--no-postprocess` lo imposta, lasciando a fitunpack il post-processing.
La ripresa in questa modalità riusa gli archivi già verificati. Un archivio
interrotto viene decodificato nuovamente per intero. Il motore
predefinito conserva la ripresa per stadio.

L'uso diretto di farc è adatto agli archivi già verificati per cui non
serve la ricostruzione specifica di fitunpack. La CLI farc non verifica
l'elenco MD5 InnoSetup e la sua opzione `--skip-existing` permette di
saltare per dimensione. Per questi motivi fitunpack conserva il controllo
sugli input e sul completamento. Il backend farc è una scelta esplicita
e può essere verificato senza sostituire i bridge esistenti.
