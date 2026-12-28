# Matrice di compatibilità Linux

| Metodo | Implementazione | Verifica preventiva |
| --- | --- | --- |
| `storing` | Copia a blocchi | Metodo supportato |
| `srep:…` | SREP nativo esterno | Risoluzione dell'eseguibile |
| `dispack070` | Bridge FreeArc esterno | Risoluzione dell'eseguibile |
| `delta` | Filtro Python | Metodo supportato |
| `magic2` | Worker Linux x86-64 | Piattaforma, presenza helper, SHA-256 |
| `rzs` | Worker Linux x86-64 per 1.03.7-stdio | Piattaforma, presenza helper, SHA-256 |
| `rzwb` | Frame singolo, worker x86-64 e helper Razor SHA-256 già riconosciuto | Piattaforma, SHA-256 e framing quando accessibile direttamente |
| Alias XTool riconosciuto da `arc.ini` | Ripristino del profilo XTL0 zstd esistente | Profilo da verificare durante l'estrazione |
| `4x4:b128mb:rzw` | Solo farc pinned, catena esatta | Metodo supportato da farc; assente nel motore nativo |
| `xt` | Parzialmente implementato, solo con `--farc`. Contenitore XTool 0.9 | Escluso da `--auto` |
| `xt2u` | Validato su dati di prova, anche di XTool ufficiale. `--farc`, oppure `--native` con [fitunpack-recon](recon-worker.md) 0.3.0. XTL0 0.7.9; 0.4-0.7.3 solo con farc e [patch](codec-resolution.md) | Escluso da `--auto` |
| `precomp`, `pref` | Precomp PCF 0.4.8, validato solo su dati sintetici. `--native` con [fitunpack-recon](recon-worker.md), oppure `--farc` | Presenza e versione del worker; escluso da `--auto` |
| `lzma`, `tor`, `rep`, `mm`, `exe`, `4x4` | Validati solo su dati sintetici. `--native` con [fitunpack-freearc](installer-components.md#fitunpack-freearc), oppure `--farc` | Presenza e versione del worker; esclusi da `--auto` |
| `grzip`, `lzp`, `dict` | Come sopra, ma solo `--native` | Come sopra |
| `ppmd` | Validato solo su dati sintetici, solo con `--farc` | Escluso da `--auto` |
| `ktsr` | Non supportato, trasformazione con chiavi | Rifiutato prima della decodifica |
| Altri metodi | Nessun profilo in questa matrice | Metodo nativo sconosciuto |

`--check-compatibility` è un controllo preliminare. Legge i metadati con
CRC e può verificare i due helper inclusi nell'installer. La disponibilità
del compilatore, i requisiti di link, i limiti relativi al payload e
l'eventuale fase di ricostruzione finale restano verifiche di estrazione.
`--doctor` mostra la disponibilità degli strumenti su PATH.
`--inspect-archives` conserva la normale verifica MD5 e riporta i metodi
dichiarati. I CRC dei file estratti richiedono la decodifica completa.

Il rapporto elenca tutti i metodi di ogni catena e il motivo di ciascun blocco.
Lo stesso controllo precede la verifica MD5 in `--auto`. Vedere
[gli stati](wiki/extraction.md#method-states-and-preflight).

Vedere [le famiglie XTool](xtool-families.md) per varianti ed evidenze.

La matrice descrive il motore nativo (`--native`), salvo indicazione esplicita.
La modalità predefinita è `--auto`: per ogni archivio sceglie la build farc
pinned, se supporta tutta la catena, altrimenti il motore nativo. La
[matrice codec](next-validation.md#matrice-codec) confronta i due backend.
La modalità `--farc` usa le capacità dell'eseguibile selezionato. Vedere
[versioni e risultati delle prove](farc-evaluation.md).
