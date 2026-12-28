# Ricostruzione finale di Super Mario Odyssey

## Verifica degli archivi e dei file finali

I cinque archivi originali hanno superato la verifica MD5. Le directory di
staging contengono cinque marcatori di completamento. Le copie pubblicate
dei tre artefatti coincidono per dimensione e CRC con la directory FreeArc
di `fg-01.bin`, metodo `srep:m3yf+magic2`.

| Artefatto | Byte | CRC FreeArc | Contenuto |
| --- | ---: | --- | --- |
| `9901451ef4a8f3c71ea9dc2cc5995769.nca.map` | 116.899 | `f5fe65fa` | Contatore little endian a 32 bit. Seguono percorsi terminati da zero e offset little endian a 64 bit |
| `9901451ef4a8f3c71ea9dc2cc5995769.nca.sml` | 36.699.691 | `fbbf518f` | Dati letterali di supporto all'assemblaggio, trattati come byte opachi |
| `9901451ef4a8f3c71ea9dc2cc5995769.x2` | 46.668 | `fcc6e014` | Dimensione finale a 64 bit e scritture letterali di lunghezza esplicita ai relativi offset |

Il manifest in `~/odyssey-analysis/app/_Redist/fitgirl.md5` coincide con
quello letto direttamente dall'installer. Contiene 46 voci. Nella
destinazione osservata prima della ricostruzione 45 MD5 coincidono, uno manca e nessuno dei 45 è
risultato corrotto. Il report identifica 4.971 intermedi e 20 file
aggiuntivi. Il file mancante è
`user/nand/user/Contents/registered/9901451ef4a8f3c71ea9dc2cc5995769.nca`,
MD5 atteso `dab8d5896a13ab75c7ba38a3e3ebbcf7`, dimensione indicata da
`.x2` pari a 6.203.061.760 byte. I due NCA più piccoli già pubblicati
corrispondono al manifest.

La prova reale ha ricompresso i 4.666 FGU, assemblato le 4.968
collocazioni con i 36.699.691 byte SML e applicato le 4.666 correzioni
x2. L'output è di **6.203.061.760 byte**, con MD5
**`dab8d5896a13ab75c7ba38a3e3ebbcf7`**. La corrispondenza ha consentito
di abilitare il profilo Odyssey in fitunpack-next. La copia su D: è stata
riletta e ha superato lo stesso MD5 prima della pubblicazione nel percorso
indicato dal manifest. Un controllo separato della release installata
ha poi restituito `FINAL_OUTPUT_VERIFIED 46 installer MD5 checks`.
Il prototipo e il
worker distribuito coincidono byte per byte sui campioni confrontati,
compreso il FGU più grande. Non sono state usate chiavi crittografiche.

Il decoder FreeArc ha pubblicato voci dichiarate nell'archivio. I tre
artefatti erano già stati prodotti a monte dal procedimento di
preparazione del pacchetto. Il programma `x2.exe`, analizzato
staticamente, legge la coppia offset/lunghezza, copia byte letterali
e imposta la dimensione finale. Le scritture osservate sull'immagine
riguardano un singolo byte nei campi di header Yaz0 dei frammenti.
Le evidenze locali collegano il builder alla ricostruzione della risorsa.
L'eseguibile `builder.exe` osservato ha sezioni PE non idonee a una
disassemblazione affidabile con il parser standard. I limiti
dell'assemblaggio sono stati ricavati dai campioni e dai test relativi.

La mappa ha 4.968 riferimenti, con riuso di risorse a offset distinti.
La directory `temp` contiene 4.666 FGU, 202 BFSTM, 56 ARAS e 44 MP4.
I riferimenti `.szs` corrispondono alla fase di ricompressione.
I riferimenti nominalmente ripetuti usano la stessa risorsa senza ripetere la ricompressione. Le copie FGU con intestazioni `SARC`, `SFAT`, `SFNT` contengono il SARC
serializzato. Per questa fase si preservano i byte degli archivi SARC,
compreso il loro padding.

Il profilo MKW in `reconstruct.py` ricrea frame Zstandard e applica HDiffPatch.
Il suo formato `.x2n` è distinto da `.x2`. Il post-processing upstream farc
riconosce patch mediante firma (HDiffPatch, VCDIFF e BSDIFF) e cerca una base
compatibile. Non esiste un percorso farc per la ricompressione SARC/Yaz0 o per
questa mappa. Disattivare `--no-postprocess` non risolve il caso.

## Ricompressione lossless

La ricetta locale, letta come dati, prescrive il livello 1 per tutti i
4.666 FGU. Le stringhe della build inclusa identificano Wiimms SZS Tools
1.53a r7308. La compatibilità richiede la stessa selezione dei token, non
soltanto la decodifica Yaz0. I batch del pacchetto e i binari proprietari
non vengono avviati.

| Progetto | Formati e integrazione | Licenza | Evidenza |
| --- | --- | --- | --- |
| [oead](https://oead.readthedocs.io/en/latest/yaz0.html) | C++/Python, SARC e Yaz0, compressore derivato da syaz0 | GPL-2.0-or-later | Prova locale 1.3.0 ai livelli 6, 7, 9. Tutti deterministici sulle fixture, stream diversi dal profilo livello 1 |
| [syaz0](https://github.com/zeldamods/syaz0) | C++/Python, Yaz0, ricerca delle corrispondenze con zlib-ng, progetto deprecato in favore di oead | GPL-2.0-or-later | Versione 1.0.1 compilata in scratch. Prove dirette ai livelli 6, 7 e 9 e confronto con oead |
| [Wiimms SZS Tools](https://github.com/Wiimm/wiimms-szs-tools) | C, contenitori Wii e Yaz0, livello 1 per questa ricetta | GPL-2.0-or-later | Il sorgente upstream documenta la ricerca classica. Il prototipo nativo usa finestra di 256 byte, ricerca greedy, corrispondenza più vecchia a parità di lunghezza |
| [YazTool](https://github.com/XyLe-GBP/YazTool) | C++, Yaz0 su contenuti SARC e altri formati, CLI Windows | MIT | Kernel dell'encoder provato in un driver Linux temporaneo. Deterministico sugli input misurati, stream diversi dal livello 1 |
| [TrueYZ](https://github.com/aboood40091/TrueYZ/commit/304eb22ee50f2930a138695c5e381805ffce76ef) | C, Yaz0 con corrispondenze lazy, sorgente MIT e attribuzione zlib | MIT | Binario compilato in scratch. Si distingue dal livello 1 anche nel numero di byte |

Un livello con lo stesso numero in un altro encoder non costituisce una
prova di compatibilità. I tempi comprendono una decodifica di controllo
con oead e l'avvio del processo per i programmi a riga di comando.

| Encoder | SARC sintetico 61.508 B | SARC locale 1.035.812 B | Tempo medio sul campione locale |
| --- | ---: | ---: | ---: |
| Worker livello 1 | 55.613 B | 583.066 B | 0,1192 s |
| YazTool | 55.585 B | 337.498 B | 3,6790 s |
| TrueYZ | 55.583 B | 337.243 B | 0,2011 s |
| oead 6 | 55.617 B | 374.300 B | 0,0368 s |
| oead 7 | 55.597 B | 345.289 B | 0,0984 s |
| oead 9 | 55.597 B | 341.561 B | 0,1085 s |
| syaz0 6 | 55.598 B | 348.002 B | 0,0373 s |
| syaz0 7 | 55.597 B | 345.115 B | 0,0852 s |
| syaz0 9 | 55.597 B | 341.561 B | 0,0804 s |

syaz0 1.0.1 è stato compilato con pybind11 3.0.1. È stata corretta
in scratch una dichiarazione duplicata di `static_ltree` in zlib-ng per
il linker attuale, senza modificare le tabelle o il match finder.
Ogni output è stato prodotto due volte e decodificato ai byte originali.
Il worker C++ isolato limita ogni input a 160 MiB e scrive i token
progressivamente. Il campione reale più grande, 162.577.416 byte, ha
prodotto 86.934.180 byte identici al prototipo livello 1. La
ricompressione ha impiegato 85,09 s durante le verifiche concorrenti.
L'RSS massimo della prova con decodifica indipendente è stato
268.616 KiB. Lavorare per risorsa permette di parallelizzare
senza cambiare i token. Il numero di worker determina la memoria massima
dedicata ai singoli input. Per 16 ripetizioni del campione da circa
1 MiB, 1, 2 e 4 worker hanno impiegato rispettivamente 2,65, 1,30 e
0,85 s e hanno prodotto lo stesso SHA-256. oead, syaz0 e YazTool sono stati valutati fuori
dal pacchetto fitunpack.

## Comandi

```bash
source_dir='/mnt/d/Torrent/Super Mario Odyssey [FitGirl Repack]'
output_dir='/mnt/d/Games/Super Mario Odyssey'
fitunpack-next "$source_dir" --verify-final -o "$output_dir" \
  --final-manifest "$HOME/odyssey-analysis/app/_Redist/fitgirl.md5"
fitunpack-next "$source_dir" --auto --check-compatibility
fitunpack-next "$source_dir" --postprocess-only -o "$output_dir"
```

`ARCHIVE_VERIFIED` riguarda i checksum degli archivi originali.
`EXTRACTION_COMPLETED` riguarda i file dichiarati dagli archivi.
`POSTPROCESS_REQUIRED` e `POSTPROCESS_UNSUPPORTED` distinguono gli
intermedi dalla riuscita della ricostruzione.
`POSTPROCESS_COMPLETED` e `FINAL_OUTPUT_VERIFIED` richiedono un
risultato verificabile. L'audit può riportare
`FINAL_OUTPUT_INCOMPLETE`, `FINAL_OUTPUT_CORRUPTED` oppure
`FINAL_OUTPUT_UNVERIFIED`. Gli intermedi restano disponibili per la ripresa. I risultati Yaz0
generati dal profilo vengono conservati in
`.fitunpack-native/odyssey-yaz0-v1`, con identificazione per sorgente,
dimensione, mtime e versione del profilo. L'assemblaggio applica le
correzioni soltanto sugli header Yaz0 riconosciuti per questo profilo.
La prova reale ha occupato circa 4,59 GB di frammenti di ricompressione
e 6,20 GB di NCA in staging.
