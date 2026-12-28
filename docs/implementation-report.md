# Rapporto di implementazione

> **Documento storico.** Riguarda le build `1.0.0+extended` e
> `1.0.0+extended.1`: versioni, hash e comandi non sono quelli attuali. Vedere
> [validazione](next-validation.md) e [release](release.md).

## Aggiornamento

La build validata è `1.0.0+extended.1`, disponibile separatamente come
`fitunpack-next`. `fitunpack` resta alla versione `1.0.0+extended`.
I commit di codice sono `c8e57f2` (RZWB seekable) e `0894251`
(backend farc). Il primo modifica il bridge Razor C++, l'orchestrazione
nativa, il controllo di compatibilità e i relativi test. Il secondo
aggiunge il selettore CLI, il backend con staging e i test descritti
nella [valutazione farc](farc-evaluation.md).

- La suite fitunpack con farc upstream selezionato ha superato **141
  test** in 4,82 s e 51.244 KiB RSS. Gli stessi test facoltativi erano
  stati eseguiti con la release farc 1.3.0.
- Il profilo `rzwb` è decodificato dal bridge o, con `--farc`, direttamente
  dal decoder Rust dell'upstream compilato. Per `xt2u` esiste una prova
  XTL0/zlib sintetica. Il campione reale resta da identificare.
- Dopo il ripristino dei tre eseguibili, `--doctor` ha confermato
  `srep`, `fitunpack-dispack` e `hpatchz`. I binari nei percorsi
  indicati hanno prodotto output identici per un round-trip SREP, un
  blocco DisPack con framing sintetico e una patch HDiff di prova.
- `~/.config/fitunpack/config.ini` imposta `output_dir = /mnt/d/Games`.
  La CLI aggiunge la sottocartella del gioco. Il mount D: è in sola
  lettura nella sessione di test. Le prove hanno scritto nel filesystem
  Linux, senza accedere a H: in scrittura.

Il wheel validato si trova in
`~/fitunpack-codec-work/final-wheels/fitunpack-1.0.0+extended.1-py3-none-any.whl`,
SHA-256 `09321c6b23188cfef93657ebb3d8bac1a8657137482a0e2ddc979fae0bdbd8d6`.
L'eseguibile `farc` in `~/.local/bin` punta all'ELF compilato nel
checkout sorgente isolato. Si può selezionare un eseguibile diverso
impostando `FITUNPACK_FARC`.

```bash
work="$HOME/fitunpack-codec-work"
PIP_NO_INDEX=1 PIP_FIND_LINKS="$work/wheels" pipx install --suffix=-next \
  --pip-args='--no-deps' "$work/final-wheels/fitunpack-1.0.0+extended.1-py3-none-any.whl"
fitunpack-next --doctor
fitunpack-next --version
```

Per rimuovere soltanto la versione parallela usare
`pipx uninstall fitunpack-next`. Il comando `fitunpack` originale e
il suo ambiente pipx restano disponibili. Il mount D: deve consentire
la scrittura prima di avviare un'estrazione con la destinazione configurata.

## Prima fase diagnostica

Il branch `extended-native-codecs` introduce il controllo preventivo
`--check-compatibility`. La release locale `1.0.0+extended` è installata
tramite pipx. Il commit del software è
`0dc09e304a5c27e21165f7c1750a67a4f3db1b96`. La base locale era
`529cadc8b479866faba6508aaf1560b2d1a5680b`, coincidente con il commit più
recente restituito dal connettore GitHub per l'unico branch upstream, `main`.

File del commit software:

- `fitunpack/compatibility.py` contiene il registro diagnostico e il controllo del prefisso Razor.
- `fitunpack/cli.py` espone il controllo come modalità indipendente.
- `fitunpack/__init__.py` e `pyproject.toml` identificano la build locale.
- `tests/test_compatibility.py` copre letture limitate al blocco, firma e dimensione dichiarata, input troncato, helper assente o con hash errato, profilo XTool non verificato e comportamento CLI.

Questo intervento aggiunge il riconoscimento del framing osservato di
`rzwb` e un esito esplicito per `xt2u`. I due decoder sono ancora
da implementare. L'analisi di `rzwb` ha distinto la variante del decoder
e la cornice osservata. Per `xt2u` occorre un campione autorizzato con
la dichiarazione dell'installer e un riferimento noto per l'output.
Vedere [le evidenze](extended-codecs.md) e [la matrice](compatibility-matrix.md).

## Verifica su Ubuntu WSL2 x86-64

| Verifica | Esito | Tempo reale | RSS massima |
| --- | --- | ---: | ---: |
| Pytest sulla base upstream | 128 test passati | 9,02 s | 51.904 KiB |
| Pytest con le modifiche | 136 test passati | 4,43 s | 50.944 KiB |
| Build a cache fredda dei bridge `crc`, `razor`, `magic2`, `zstd_bridge`, `folder_zstd` | Cinque compilazioni e link riusciti | 18,42 s | 191.748 KiB |
| Preflight dalla CLI installata, quattro archivi locali | Tre blocchi `rzwb` individuati, codice 3 previsto | 1,24 s | 24.280 KiB |
| `--inspect-archives` con MD5 sui medesimi archivi | 4/4 MD5 e CRC dei metadati passati | 96,68 s | 51.648 KiB |

Le misure sono singole esecuzioni con `/usr/bin/time`. Non misurano il
throughput dei decoder. La suite esistente esercita i controlli CRC e
la ricostruzione con fixture. Questa sessione non ha decodificato
un payload reale `rzwb` o `xt2u` e non ha prodotto un CRC di output per
questi due metodi. La compilazione dei bridge attesta il build, mentre
la compatibilità effettiva dei decoder rimane circoscritta alle prove
esistenti. Il percorso di estrazione e la logica di ripresa sono identici
alla base.

Sono stati usati `innoextract`, `file`, `strings` e `objdump` per l'analisi
statica. REA e Ghidra non sono stati trovati nei percorsi controllati.
L'avvio della sandbox di prova con bubblewrap e isolamento di rete è
fallito su `NETLINK_ROUTE`; nessun helper Windows è stato eseguito. I
componenti estratti sono rimasti nella directory locale di lavoro. Nessuna
scrittura è stata effettuata sotto `/mnt/h`.

`--doctor` ha trovato `innoextract`, `cc`, `g++`, libzstd e `zstd`.
Nel PATH di questa sessione mancavano `srep`, `fitunpack-dispack` e
`hpatchz`. La ricerca nelle directory locali controllate non ha trovato
questi tre strumenti. Il bridge DisPack richiede anche il sorgente FreeArc.
Non sono state introdotte dipendenze di runtime.

## Installazione e aggiornamento

La cronologia della shell mostra un precedente `pipx install fitunpack/`.
All'inizio del lavoro il comando, la distribuzione Python e gli ambienti
pipx erano assenti. Il wheel di rollback è quindi ricostruito dal commit
upstream di base. Il nuovo comando in `~/.local/bin/fitunpack` punta al
venv di pipx ed espone `1.0.0+extended`.

Wheel locale:

`~/fitunpack-codec-work/wheels/fitunpack-1.0.0+extended-py3-none-any.whl`

SHA-256 `8cb4498dbbff92b2f5c2722cd0df911d01176248bfca77ebdda127ca8969eed4`.

Per aggiornare dal checkout, eseguire i test e costruire un wheel in una
directory dedicata. L'aggiornamento ripete l'installazione da quel wheel.
Il wheel di pip fornito da Ubuntu permette l'inizializzazione offline di
pipx.

```bash
cd ~/fitunpack
python3 -m pytest -q
work="$HOME/fitunpack-codec-work"
python3 -m pip wheel --no-build-isolation --no-deps --wheel-dir "$work/wheels" .
PIP_NO_INDEX=1 PIP_FIND_LINKS="$work/wheels" pipx install --force --pip-args='--no-deps' \
  "$work/wheels/fitunpack-1.0.0+extended-py3-none-any.whl"
fitunpack --version
fitunpack --doctor
```

Per ripristinare il software upstream usare il wheel di rollback, con
SHA-256 `0d3d96fe1a46cf2c8e7d94e57510733de4f91fb04892b4dad52a3acb189321c3`.

```bash
work="$HOME/fitunpack-codec-work"
PIP_NO_INDEX=1 PIP_FIND_LINKS="$work/wheels" pipx install --force --pip-args='--no-deps' \
  "$work/rollback/fitunpack-1.0.0-py3-none-any.whl"
fitunpack --version
```

Per tornare allo stato iniziale osservato, in cui il comando mancava,
usare `pipx uninstall fitunpack`.
