# Validazione di fitunpack-next su WSL2

Installazione, aggiornamento e rollback sono in [Release](release.md). Il blocco
`ktsr` è descritto nel [caso Pokopia](pokopia-case.md).

## Revisioni e baseline

Il repository di sviluppo è `~/fitunpack`, ramo `extended-native-codecs`.
La baseline dell'integrazione è `9817d4e`. I commit di sviluppo sono
`635a442` per la selezione per archivio e `21f60f7` per gli stati di
ricostruzione e la verifica finale.

Il checkout farc si trova in `~/fitunpack-codec-work/sources/farc`, ramo
`main`, revisione `3ab222bc15e76434c08d64413d7edbf4e957ebc1`. Il confronto
GitHub tra tale revisione e `main` ha restituito zero commit di differenza.
farc è distribuito con doppia licenza MIT o Apache-2.0. Il binario della
baseline ha SHA-256
`58fd130eac5f9179fbd983e08003872ce2c47d4899f16f4785610652ec1f8f66`.
La compilazione release locale con la sola correzione al test HDiff ha
prodotto SHA-256
`3d2b6ccff01f63dffa42adf174660aecd9853a16dc74440a86ac3dc56418b56a`.

`farc-core` interpreta `MethodChain`, risolve i nomi tramite `CodecRegistry`
ed esegue i decoder in ordine inverso. Il backend `xt` gestisce il contenitore
legacy 0.9/Reflate. Il backend `xtool` gestisce XTL0. Le registrazioni per
prefisso della famiglia `xt2*` indicano quale decoder tenta di leggere il
flusso. La compatibilità del profilo si stabilisce con il formato effettivo e
l'integrità dei byte finali. `farc-cls` offre worker configurabili e plugin
nativi. L'invocazione da fitunpack rimuove le variabili `FARC_*`, usa una
directory di staging isolata, abilita il CRC per file e lascia il
post-processing a fitunpack mediante `--no-postprocess`.

## Matrice codec

| Metodo | Farc con `--auto` | Fitunpack nativo | Evidenza e limiti |
| --- | --- | --- | --- |
| storing | Sì | Sì | CRC personalizzato, MD5 archivio e rifiuto della mutazione nella suite |
| magic2 | Sì | Helper SHA-256 fisso | Le famiglie di payload già estratte sono coperte dai test precedenti |
| srep | Sì | Worker Linux | Budget farc regolabile per lo storico SREP |
| dispack070, delta, rzs | Sì | Decoder o helper versionati | Catena reale MKW `fg-02.bin` verificata con CRC `0x0895171b` |
| rzwb | Sì | Frame Razor RZWB verificato | Baseline su 275 file. Nuova prova su Odyssey `fg-05.bin` con CRC dei 20 file |
| 4x4:b128mb:rzw | Sì | Assente | Catena esatta presente in Odyssey `fg-03.bin`; marker di staging verificato e 44 MP4 dichiarati |
| xt4mkw1–5 | Fitunpack selezionato per tutto l'archivio | Profilo MKW SHA-256 e alias specifici | XTL0/Zstandard e correzioni. L'archivio che contiene gli helper precede il consumatore |
| xt | Sperimentale; profilo Pokopia non supportato | Assente | Fixture legacy a soli letterali e mutazione rifiutata. Prefisso reale con chunk da 128 MiB e record iniziali con identificatore 0. La variante Reflate in farc accetta l'identificatore 1 |
| xt3u | Sperimentale | Worker 0.3.0, solo fixture sintetiche | Un archivio reale completo, solo record LZ4HC: 1292 CRC e 1292 MD5 corretti con farc. Gli altri alias `xt3*` restano da esaminare. Vedere [Famiglie XTool](xtool-families.md#caso-xt3u) |
| xt2u | Sperimentale | Worker 0.3.0, solo fixture sintetiche | Fixture XTL0/zlib con CRC corretto. Sul campione RPG parziale è stato osservato XTL0 con un descrittore che inizia per `unity:l`. Copia locale incompleta e nessuna prova CRC end-to-end. Vedere [Famiglie XTool](xtool-families.md) |
| ktsr | Assente | Assente | `arc.ini` identifica un filtro stdin/stdout separato. Il worker PE dichiara contenitori KTSR, chiavi e un autotest Blowfish. Nessuna implementazione della trasformazione con chiavi |

`--auto` seleziona un backend per l'intera catena di ciascun archivio.
`--native`, `--farc` e `--external` mantengono la selezione forzata. La
modalità automatica considera solo la build farc con hash atteso.
Una decodifica scelta che fallisce interrompe l'operazione e non viene
ritentata con un decoder diverso. L'esecuzione di un archivio farc non
duplica le fasi native. Il file verificato può essere riutilizzato da resume.
I metadati disponibili al controllo preventivo possono confermare il
profilo e la presenza dichiarata degli helper. L'hash degli helper contenuti
in altri archivi viene controllato dopo la loro decodifica.

## HDiffPatch e prestazioni

La causa dei sei test HDiff originali è lo shift di otto bit su `u8`
eseguito dal solo generatore di fixture, quando il numero di bit di tag è
zero. La [patch di test](../packaging/farc/hdiff-test-tag.patch) elimina
l'overflow e il core riporta 101 test passati e 4 ignorati. Il workspace
completo aveva quattro fallimenti per file di riferimento assenti, ignorati dal
Git upstream. I due PCF sono stati
[risolti](#test-rust-con-fixture-mancanti); restano `patches/old.bin` e
`patches/new.bin`. Il percorso di ricostruzione fitunpack
continua a usare `hpatchz` e il manifest originale.

Campioni reali, build release ricompilata, CRC per file, budget storico
SREP 512 MiB. Le misure includono lettura da D: mentre l'host svolgeva
altre verifiche. La RAM è l'RSS massimo dell'intero processo farc.

| Archivio | File | Byte decodificati | Tempo | Throughput | RSS massimo |
| --- | ---: | ---: | ---: | ---: | ---: |
| MKW fg-02 | 38 | 194.412.613 | 38,37 s | 4,8 MiB/s | 559.432 KiB |
| Odyssey fg-05 | 20 | 9.280.802 | 2,28 s | 3,9 MiB/s | 54.196 KiB |

Lo storico SREP è l'unica allocazione controllata dal relativo budget.
Il picco di spazio temporaneo complessivo non è misurato da `time`.
Per MKW fg-02 i tempi di stadio concorrenti sono 38,253 s (rzs),
38,267 s (delta), 38,277 s (dispack070) e 38,285 s (srep). Per Odyssey
fg-05 sono 2,001 s (rzwb), 2,041 s (delta), 2,067 s (dispack070) e
2,128 s (srep). I tempi di stadio si sovrappongono.

```bash
RUST_LOG=farc_core::pipeline=debug /usr/bin/time -v \
  farc extract --verify-crc --no-postprocess --ram-limit-mb 512 \
  -o /percorso/scratch/fg-02 '/mnt/d/Games/Mario Kart World/fg-02.bin'
```

La prova mista sintetica ha attraversato entrambi i backend con CRC,
pubblicazione e resume. Il run reale MKW ha verificato tutti i file
dichiarati nei tre archivi, con native per fg-01 e farc per fg-02/03.
I cinque stadi XTL0 hanno ripristinato 24.127.273.288 byte FreeArc.
La prima fase di post-processing si è fermata al controllo dimensioni
di HDiffPatch con Zstandard di sistema. La ripresa dal contenuto già
estratto ha superato HDiffPatch `-C-all` con Zstandard 1.4.0.
La ripresa ha pubblicato `games/MKW.nup` (23.368.463.054 byte,
MD5 `7a1cd24ed10ec618538ed2694887e8a8`) e verificato **39/39** MD5 del
manifest. Ha richiesto 12 min 09,07 s, 67,85 s CPU utente, 41,83 s CPU
di sistema, 50.064 KiB RSS e 47.034.264 blocchi di output osservati
da `time`. Il throughput apparente sul file pubblicato è 30,6 MiB/s,
includendo ricompressione, patch, copia e verifica. La copia
validata è stata eliminata il 2026-12-16 per liberare spazio: restano i log e questi valori.

I log di esecuzione locali si trovano in `~/fitunpack-codec-work/validated`.

## Release extended.6

Costruita dal commit `1f04a62`. Wheel SHA-256
`8d14b0a42236ea9c4e0a5aa2783039e23a4132840929b484bf717c229abf9da3`.

| Verifica | Risultato |
| --- | --- |
| Suite sulla wheel installata, con farc | 253 superati, 1 saltato per costruzione |
| Pausa con decoder reali | farc e `srep`: processi fermi, I/O invariato per 5 s, output identico |
| Spazio esaurito durante la pubblicazione su un tmpfs reale | Errore, nessun file parziale. La ripresa non ripete la decodifica |
| Ripresa tra extended.5 e extended.6 | Funziona nei due versi senza `--work-dir` |
| Limite RAM, archivio sintetico da 1 GiB con farc | 768 e 1024 MiB: riuscito. 300 e 512 MiB: worker fermato con messaggio |
| Magic2, limite di tempo durante la pausa | Verificato sul timer del worker, non su un payload Magic2 reale |
| Profili reali MKW e Odyssey | **Non rieseguiti** |

### Benchmark extended.5 e extended.6

Archivio sintetico `srep:m3`, 583 MiB verso 1 GiB, 4 CPU, 7,6 GiB di RAM. Due
ripetizioni per caso, tempo fino al completamento di `sync`. Tutti gli output
sono identici all'originale. [Dati](../benchmarks/release/extended.6.json).

| Backend e filesystem | extended.5 | extended.6 | CPU extended.5 | CPU extended.6 |
| --- | ---: | ---: | ---: | ---: |
| farc, ext4 | 26,7 / 35,7 s | 36,7 / 25,2 s | 10,7 / 7,3 s | 7,5 / 7,8 s |
| farc, NTFS | 28,5 / 43,8 s | 39,6 / 61,1 s | 6,1 / 5,8 s | 7,0 / 11,4 s |
| farc, `--work-dir` ext4 e output NTFS | | 55,3 / 91,9 s | | 9,2 / 9,0 s |
| native, ext4 | 36,2 / 37,0 s | 34,2 / 49,4 s | 8,4 / 8,0 s | 3,5 / 4,4 s |
| native, NTFS | 82,1 / 74,5 s | 70,1 / 67,0 s | 6,6 / 7,1 s | 4,0 / 3,9 s |
| native, `--work-dir` ext4 e output NTFS | | 60,9 / 71,0 s | | 5,5 / 7,3 s |

- **CRC nativo:** da 276 a 1060 MiB/s (mediana di 5). Riduce la CPU del backend
  nativo, ma il tempo totale dipende dal disco e varia troppo per dimostrare un
  guadagno.
- **`--work-dir` con farc è più lento:** aggiunge una copia e raddoppia il picco
  di disco (2 GiB invece di 1). Con il backend nativo il tempo è simile
  all'output diretto su NTFS. Serve a tenere i dati di ripresa su ext4, non ad
  accelerare.
- **Dimensione dei buffer:** tra 1 e 32 MiB non c'è un vantaggio coerente.
  Scrittura 54-74 MiB/s su ext4 e 40-62 MiB/s su NTFS.

### Flussi SREP Future-LZ

L'encoder `srep` 3.93a locale produce talvolta flussi errati con `-m1f`, `-m3f` e
`-m5f`. Sui file fino a 256 MiB farc e `srep -d` rifiutano gli stessi flussi e
accettano tutti gli altri. Il difetto è quindi attribuito all'encoder. Usare
`-m3` per le fixture.

## Release extended.5

| Verifica | Risultato |
| --- | --- |
| Suite con farc installato | 222 test superati |
| Spazio su ext4, archivio sintetico da 60 MiB | 121 MiB con extended.4, 61 MiB con extended.5 |
| Hard link e `flock` su DrvFS (`/mnt/d`) | Funzionanti, blocchi condivisi tra staging e output |
| Stima del picco MKW | 113 GB stimati contro 107,4 GB misurati con extended.4 |
| Profili reali MKW e Odyssey | **Non rieseguiti** con extended.5. Le prove reali restano quelle di extended.4 |

Le modifiche alla pausa correggono un difetto di extended.4: i limiti di tempo
degli stadi continuavano a scorrere durante la sospensione e potevano
terminare il decoder alla ripresa.

### xt e xt2u

Entrambi restano sperimentali ed esclusi da `--auto`. Varianti, diagnosi del
campione RPG e fixture sono in [Famiglie XTool](xtool-families.md).

### Test Rust con fixture mancanti

Due dei quattro test sono risolti. Precomp 0.4.8 originale (`a11b077`,
compilato con `-DCMAKE_C_FLAGS="-include assert.h"`) ha generato i riferimenti
con `precomp -r`. Il decoder Rust produce gli stessi byte con 1 e 4 thread.

| File in `fixtures/pcf` | Byte | SHA-256 |
| --- | ---: | --- |
| `mix.bin` | 107.323 | `1263f14ee9d3d931de6dd0c2d95bc75e806defd0b4856b6eb9ab6298cdedd741` |
| `mjpg.bin` | 529.420 | `e95ae0e457cfd8c8e9ab20546f798bae16396dc2ddac3436b88ddc081f8daf1c` |

I due test su `patches/old.bin` e `new.bin` restano bloccati: le patch
contengono solo le differenze e il file di partenza non è ricavabile.

## Sonde XTool su campioni reali

La sonda [inspect-xt-prefix.rs](../native/inspect-xt-prefix.rs) legge un
intervallo compresso dichiarato e apre una pipeline Magic2/SREP con una
coda limitata e un budget SREP di 256 MiB. Si arresta dopo 32 byte
decodificati. Il percorso `ktsr` resta escluso dalla sonda.

- Pokopia fg-01, offset 31, 3.507.322.789 byte compressi dichiarati.
  Il prefisso è XTool 0.9 e dichiara 4.110 record nel primo chunk.
- RPG fg-01, offset 31 e solo 2.220.883.937 byte fisicamente leggibili
  dopo l'offset. Il blocco completo dichiarato avrebbe 3.769.703.028
  byte compressi. Il prefisso reale ha firma XTL0.

Per compilare la sonda usare gli artefatti Rust della build release
di farc, con lo stesso compilatore e le stesse dipendenze:

```bash
work="$HOME/fitunpack-codec-work"
export CARGO_HOME="$work/rust/cargo" RUSTUP_HOME="$work/rust/rustup"
release="$work/farc-next-build/release"
link_args=()
while IFS= read -r -d '' dir; do
  link_args+=("-Ldependency=$dir" "-Lnative=$dir")
done < <(find "$release" -type d -name out -print0)
"$CARGO_HOME/bin/rustc" --edition=2024 -O -Cpanic=abort   --extern "farc_core=$release/libfarc_core.rlib" "${link_args[@]}"   "$HOME/fitunpack/native/inspect-xt-prefix.rs" -o "$work/validated/inspect-xt-prefix"
```

La prova indipendente con `hdiffz` ha generato patch sintetiche raw,
zlib e zstd e le ha verificate byte per byte con `farc-core`.
Sono stati rifiutati i troncamenti e la firma alterata per tutti e tre
i formati.
