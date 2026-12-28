# Estensione dei codec nativi

> Evidenze raccolte durante lo sviluppo di `rzwb`. Per lo stato attuale dei codec
> vedere la [matrice codec](next-validation.md#matrice-codec).

`fitunpack CARTELLA --check-compatibility` legge i metadati FreeArc e
controlla i prerequisiti noti delle catene selezionate. Estrae staticamente
`arc.ini` e i due helper con profili SHA-256 già riconosciuti in una directory
temporanea. Il risultato è di sola lettura rispetto agli archivi e alla
destinazione. Il comando restituisce 3 se trova metadati illeggibili,
un prerequisito mancante o un metodo privo di verifica. Il codice 0 indica
il superamento dei controlli implementati. Per verificare gli MD5 forniti
dal distributore usare `--verify-only`. L'estrazione normale verifica i CRC
dei file prodotti.

## Razor rzwb

Nel campione locale `arc.ini` dichiara `rzw d f2 f1 1023 1023`,
`header=0`, `solid=0`, `dmem=700`, con `packedfile=f2` e `datafile=f1`.
Il valore `dmem` è una dichiarazione FreeArc, non una misurazione di RAM.
Il wrapper i386 importa `CreateProcessW` e contiene la riga di comando
`"%s\rz.exe" -o %s -y e %s *`. `rz.exe` è PE32+ AMD64, con
banner Razor Archiver 1.00 DEMO/TEST del 2017-09-08 e import da
KERNEL32, msvcrt, SHELL32, SHLWAPI e WINMM.

| Componente | SHA-256 |
| --- | --- |
| `rzw.exe` | `52c28d2f80b18bd237de3243fdbe326ab1bd278ba52026ee524431f16aa52905` |
| `rz.exe` | `4a4c7c3705b493944367d390a2256ba1f65a358a2411580fac28075caf934a0d` |
| `rz-1.03.7-stdio.exe` del profilo RZS | `a84ccbd5083f45bf2d085ad0942619033376d4c5ed17a9263a4f34826a14c550` |

Nei cinque blocchi `rzwb` esaminati in due repack, i primi quattro byte
interpretati come intero little-endian coincidono con la dimensione packed
dichiarata da FreeArc. Seguono i byte `43 4d 28 05` a offset 4.

| Campione | Blocchi | Dimensioni packed in byte |
| --- | --- | --- |
| Mario Kart 8 Deluxe | fg-02, fg-03, fg-04 | 139919946, 46524714, 3891468 |
| Super Mario Odyssey | fg-04, fg-05 | 60257580, 2504921 |

Nel profilo `rzs` la stessa firma segue due interi little-endian da 64 bit
ed è a offset 16. Il bridge usa indirizzi e chiamate Microsoft x64
dell'immagine 1.03.7-stdio. Con letture sequenziali il decoder ha rifiutato
il flusso `rzwb`; con seek reali ha letto correttamente l'archivio Razor
interno. I record decodificati contengono una directory priva di dati e un
file regolare. Il profilo supportato accetta un singolo frame il cui intero
iniziale include i quattro byte del prefisso.

Il bridge `rzwb` riutilizza la stessa immagine 1.03.7-stdio già identificata
da SHA-256 per `rzs`. L'eseguibile 1.00 del wrapper originale non viene
caricato. Il bridge fissa un massimo di 256 MiB packed, 512 MiB di finestra
e output, 1 GiB di spazio di indirizzamento e quattro ore per stadio. Il
risultato parziale resta privato fino al controllo della dimensione e del CRC
Razor. La pipeline continua con delta, DisPack, SREP e i CRC FreeArc dei
singoli file.

Il componente può provenire dall'installer, da
`$XDG_DATA_HOME/fitunpack/rz-1.03.7-stdio.exe` (predefinito
`~/.local/share/fitunpack`), oppure dal percorso esplicito
`FITUNPACK_RZWB_HELPER`. La verifica SHA-256 precede il caricamento.

| Campione | Blocco | Byte Razor decodificati | CRC32 Razor |
| --- | --- | ---: | --- |
| Mario Kart 8 Deluxe | fg-02 | 280180773 | `37be21e4` |
| Mario Kart 8 Deluxe | fg-03 | 187077007 | `be638a31` |
| Mario Kart 8 Deluxe | fg-04 | 12052027 | `b6a298c9` |
| Super Mario Odyssey | fg-04 | 231696258 | `5d66d127` |
| Super Mario Odyssey | fg-05 | 8708029 | `d156b390` |

Tutti e cinque i blocchi hanno superato anche la verifica dei CRC FreeArc
dopo gli altri stadi. Una mutazione a tre quarti del payload di fg-04 è
stata rifiutata. Una prova interrotta prima di DisPack ha ripreso usando
Razor e delta dalla cache e ha verificato di nuovo tutti i file prodotti.

## XT2U

> Sezione storica. Lo stato attuale è in [Famiglie XTool](xtool-families.md).

Il nome è noto dalla catena riportata `xt2u+srep:m3yf+magic2`.
Manca un campione di quel blocco con il relativo `arc.ini`. Di conseguenza
magic, framing, versione, SHA-256, ABI, dipendenze, parametri e limiti
di `xt2u` restano indeterminati. In quella catena i byte da identificare
sarebbero l'output dello stadio SREP, dopo Magic2.

Il backend corrente interpreta alias `xtool.exe decode` e usa un ripristino
XTL0 con trasporto grezzo e descrittori zstd specifici, limitati a 128 MiB per
flusso. Vedere [le note XTool](../native/xtool-notes.md) per il profilo 0.9.2.
Il valore di un alias da solo non identifica il contenuto o l'algoritmo.

La cartella autorizzata `D:\Torrent\Mario Kart 8 Deluxe [FitGirl Repack]`
dichiara `srep+magic2` e tre catene `rzwb`. Il suo `arc.ini` non contiene
`xt2u`. La [prova farc](farc-evaluation.md) usa un flusso XTL0/zlib
sintetico con quel nome per verificare il dispatch e la ricostruzione.
Per la compatibilità del profilo reale serve ancora il blocco subito dopo
SREP, la sezione `arc.ini` pertinente e un CRC o SHA-256 attendibile.
