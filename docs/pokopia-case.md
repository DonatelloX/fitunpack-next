# Pokopia e il metodo ktsr

Il controllo MD5 dei due archivi originali è riuscito. `fg-01.bin`
dichiara `ktsr+xt+srep:m3yf+magic2` e un solo file,
`Pokopia.nup`, da 7.283.555.563 byte con CRC FreeArc `f01765b9`.
Il manifest dell'installer attende `games/Pokopia.nup` con MD5
`b67c77185b009df4bceffa5b4acb23dd`. Nei percorsi di lavoro esaminati
non è stata trovata una copia già ricostruita con cui verificare
questo risultato.

## Componenti inclusi in setup.exe

`setup.exe` è un eseguibile Windows PE32 di Inno Setup. La firma incorporata
indica Inno Setup 5.5.0 Unicode e `innoextract` rileva la versione dei dati
`5.5.0.1 (unicode)`.

L'estrazione statica con `innoextract` ha recuperato `arc.ini`, `ISDone.dll`,
`unarc.dll`, `xtool.exe` e `ktsr.exe` dalla sezione temporanea del setup.
`ISDone.dll` esporta `ISArcExtract` e contiene i riferimenti a `unarc.dll` e
`FreeArcExtract`. `unarc.dll` esporta `FreeArcExtract` e importa
`CreateProcessW`. Le dichiarazioni in `arc.ini` definiscono due filtri con
input e output su pipe:

| Metodo | Comando dichiarato |
| --- | --- |
| `xt` | `xtool.exe d:precomp:t100p - - <stdin> <stdout>` |
| `ktsr` | `ktsr.exe <stdin> <stdout>` |

La decompilazione statica con Ghidra 12.2 conferma che `ISArcExtract`
cambia directory di lavoro, carica `unarc.dll` e risolve `FreeArcExtract`
con `GetProcAddress`. In `unarc.dll` una routine cerca e legge
`arc.ini`, mentre la routine che invoca `CreateProcessW` configura gli
handle di input, output ed errore standard per il processo figlio.
L'estrazione completa con i decoder originali resta da convalidare.

## Origine della chiave KTSR

La decompilazione del worker mostra che la chiave è nel singolo contenitore
KTSR ricevuto su stdin. Il worker copia l'intestazione di 64 byte, legge la
lunghezza della chiave all'offset `0x20` e passa alla routine di inizializzazione
i byte che iniziano all'offset `0x21`. Con una lunghezza fuori dall'intervallo
1–30, copia il contenitore senza trasformarne il contenuto. L'interfaccia
documentata dal binario offre i flag `-a`, `-v` e `-t` e non richiede una
chiave sulla riga di comando. Il binario descrive questa direzione come
`Encrypts`: nello stadio di estrazione ripristina i dati cifrati previsti
dal contenitore finale.

Questa analisi individua la sorgente della chiave. La compatibilità di un
worker Linux va verificata confrontandone l'output con l'originale su dati
autorizzati. Vedi il [backend per decoder locali](wiki/stage-decoders.md).

## Compatibilità e verifica

Per la copia in `/mnt/d/Games/Pokemon Pokopia` manca il manifest dei checksum
degli archivi. Il riscontro MD5 storico citato sopra riguarda i campioni
documentati in precedenza.

Il software [vgmstream](https://github.com/vgmstream/vgmstream/blob/master/doc/FORMATS.md)
riconosce KTSR come contenitore audio. La riproduzione audio non produce
una ricostruzione bit-exact del file `.nup`. La pipeline osservata non
ha un percorso verificato che rispetti il vincolo sulle chiavi. Anche
il prefisso di `xt` rivela la variante legacy con identificatore 0,
fuori dalla copertura del decoder Reflate di questa revisione.

La modalità `--farc` con il binario pinned segnala `ktsr` durante il
controllo dei metodi, prima di avviare il decoder. Una nuova esecuzione
con gli stessi input non elimina l'incompatibilità. Il secondo archivio è
separato. Una prova in modalità automatica con il solo `fg-02.bin` ha scelto
farc e verificato il CRC di 38 file per 150.806.487 byte. Il CRC di
`Pokopia.nup` e il suo MD5 finale restano da verificare.

```bash
fitunpack-next '/mnt/d/Torrent/Pokemon Pokopia [FitGirl Switch 2 Repack]' \
  --auto --check-compatibility
```
