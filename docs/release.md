# Installazione, aggiornamento e rollback

Procedura per l'ambiente WSL2 di sviluppo. `fitunpack-next` è il launcher della
release versionata; `fitunpack` è il nome del comando nel pacchetto. I risultati
delle prove sono nel [rapporto di validazione](next-validation.md).

## Release attiva e rollback

| Release | Contenuto | Stato al 17 dicembre 2026 |
| --- | --- | --- |
| extended.13 | [ZSTDrec, OGGRE e patch x2n di World of Goo 2](wiki/postprocessing.md#world-of-goo-2-resource-patch) | Attiva con `recon-0.3.1` e Zstandard 1.5.2 per ZSTDrec |
| extended.12 | [Ricostruzione VCDIFF/Yaz0 e verifica NSP](wiki/postprocessing.md), [decoder locali](wiki/stage-decoders.md) | Disponibile per il rollback con `recon-0.3.1` |
| extended.11 | Metadati del FreeArc ufficiale, [LZ4HC di XTool 0.7.9 senza plugin](xtool-families.md#prova-su-archivi-ufficiali-di-prova-2026-12-16) | Disponibile per il rollback con `recon-0.3.1` |
| extended.10 | [Famiglie di codec](codec-registry.md#famiglie-e-alias), [generazioni XTL0](codec-resolution.md), [componenti degli installer](installer-components.md) | Installata, attiva in precedenza con `recon-0.3.0` |
| extended.9 | [Contratto del worker](recon-worker.md), stadi Precomp, [I/O](io-performance.md) | Installata |
| extended.8 | [Registro per variante, protezioni sui percorsi](codec-registry.md) | Installata |
| extended.7 | Rapporto su tutti i metodi bloccanti, preflight prima dell'MD5 | Installata |

Le release stanno in `~/.local/share/fitunpack-next/releases/<versione>`, il worker
in `~/.local/libexec/fitunpack-next/recon-<versione>` con `SHA256SUMS` e licenze.
Extended.9 richiede il worker 0.2.0 (API 1); la 0.1.0 viene segnalata come
incompatibile. Extended.8 e .7 funzionano con entrambi. Da extended.10 serve la 0.3.0 per
`--probe-payload` e per XTool con `--native`.

Per tornare a extended.10 con il suo worker:

```bash
releases="$HOME/.local/share/fitunpack-next/releases"
for tool in fitunpack-next:fitunpack pfs0-tool:pfs0-tool; do
  ln -s "$releases/1.0.0+extended.10/bin/${tool#*:}" "$HOME/.local/bin/.${tool%:*}.new"
  mv -Tf "$HOME/.local/bin/.${tool%:*}.new" "$HOME/.local/bin/${tool%:*}"
done
ln -s "$HOME/.local/libexec/fitunpack-next/recon-0.3.0/fitunpack-recon" "$HOME/.local/bin/.recon.new"
mv -Tf "$HOME/.local/bin/.recon.new" "$HOME/.local/bin/fitunpack-recon"
fitunpack-next --version
```

Lo stesso ciclo con `1.0.0+extended.12` e `recon-0.3.1` torna alla release precedente. Usa `1.0.0+extended.13` con lo stesso worker per riattivare la release corrente. Per
extended.9 usare `recon-0.2.0`. Il formato dei dati di ripresa non è cambiato.

Extended.11 non attiva due componenti facoltativi:

- farc con `xtl0-generations.patch`, per gli stream di XTool 0.4-0.7.3. È installato in
  `farc-3ab222b-xtl0.2` e si sceglie con `FITUNPACK_FARC`.
- `fitunpack-freearc`, da [compilare](installer-components.md#fitunpack-freearc) e
  scegliere con `FITUNPACK_FREEARC`.

## Uso

```bash
fitunpack-next --doctor
fitunpack-next /percorso/repack --auto --check-compatibility
fitunpack-next /percorso/repack --auto --farc-ram-limit-mb 512 -o /percorso/giochi
fitunpack-next /percorso/repack --auto --interactive-pause -o /percorso/giochi
fitunpack-next /percorso/repack --verify-final -o /percorso/giochi
fitunpack-next /percorso/repack --postprocess-only -o /percorso/giochi
```

Senza una destinazione esplicita, il percorso WSL è
`/mnt/d/Games/<nome pacchetto>`. Gli archivi autonomi senza installer
hanno sottocartelle per archivio. I pacchetti con installer usano la
disposizione condivisa prevista dai manifest e dai profili di assemblaggio.

Dopo verifica della versione installata, sono eliminabili le directory
Cargo `target` o `farc-next-build` prive di collegamenti attivi e le
directory create per i benchmark i cui risultati siano stati salvati. Verificare prima
che siano terminati i processi che le usano.
Le directory `.fitunpack-native` e gli intermedi Odyssey contengono dati di
ripresa o di ricostruzione e vanno conservati durante le operazioni.

## Percorsi di installazione nell'ambiente corrente

- Binario farc verificato: `~/.local/libexec/fitunpack-next/farc-3ab222b/farc`.
  La stessa directory contiene `REVISION` e `SHA256SUMS`.
- Release Python: `~/.local/share/fitunpack-next/releases/<versione>`.
- Worker recon: `~/.local/libexec/fitunpack-next/recon-<versione>/fitunpack-recon`.
- Worker MKW: `~/.local/libexec/fitunpack-next/zstd-1.4.0/fitunpack-folder-zstd`.
- Baseline originaria: `~/.local/share/pipx/venvs/fitunpack-next`.
- Launcher in `~/.local/bin`: `fitunpack-next`, `pfs0-tool`, `fitunpack-recon` e `farc`.

Per vedere che cosa è attivo:

```bash
readlink -f "$HOME/.local/bin/"{fitunpack-next,pfs0-tool,fitunpack-recon,farc}
```

## Costruire e installare una nuova versione

Prima aggiornare il numero in `pyproject.toml` e `fitunpack/__init__.py`, eseguire i
[test](wiki/operations.md#tests) e creare il commit. Costruire sempre da un worktree
Git separato: un'altra sessione può modificare il checkout durante la build.

```bash
set -e
revision=HEAD   # commit verificato
work="$HOME/fitunpack-codec-work"
version="$(git -C "$HOME/fitunpack" show "$revision:fitunpack/__init__.py" | cut -d'"' -f2)"
build_dir="$work/release-$version"
release_dir="$HOME/.local/share/fitunpack-next/releases/$version"
test ! -e "$release_dir"   # non sovrascrivere una release installata
git -C "$HOME/fitunpack" worktree add --detach "$build_dir" "$revision"
cd "$build_dir"
python3 -m pip wheel --no-build-isolation --no-deps --wheel-dir "$work/final-wheels" .
python3 -m venv "$release_dir"
"$release_dir/bin/python" -m pip install --no-index --no-deps \
  "$work/final-wheels/fitunpack-$version-py3-none-any.whl"
"$release_dir/bin/fitunpack" --version
"$release_dir/bin/fitunpack" --doctor
```

Eseguire i blocchi in una shell dedicata, perché `set -e` la chiude al primo errore.
Se i controlli riescono, spostare i launcher nella stessa shell:

```bash
for tool in fitunpack-next:fitunpack pfs0-tool:pfs0-tool; do
  ln -s "$release_dir/bin/${tool#*:}" "$HOME/.local/bin/.${tool%:*}.new"
  mv -Tf "$HOME/.local/bin/.${tool%:*}.new" "$HOME/.local/bin/${tool%:*}"
done
```

Aprire poi una nuova shell di login WSL e ripetere `fitunpack-next --version` e
`fitunpack-next --doctor`. Se cambia anche il worker, installarlo in una nuova
directory `recon-<versione>` e spostare il link come nel
[rollback](#release-attiva-e-rollback). Aggiornare infine la tabella delle release.

Conservare la release e il worker precedenti. Il binario farc va tenuto fuori dalla
directory `target` di Cargo ed è fissato tramite SHA-256: resta valido anche dopo il
rollback Python.

### Ritorno a versioni molto vecchie

Extended.5 e extended.6 riprendono a vicenda gli alberi `.fitunpack-native` (prova
sintetica). Dopo `--cleanup` extended.5 ignora `cleanup.json` ed estrae di nuovo dagli
archivi originali. La baseline originaria resta in
`~/.local/share/pipx/venvs/fitunpack-next/bin/fitunpack`.

## Worker Zstandard esatto per MKW

Il worker di ricompressione per la patch MKW controlla la versione
della libreria contro `10400`. Il componente installato usa linking
statico della sola Zstandard 1.4.0. Le versioni Zstandard di sistema
restano disponibili per gli altri usi. [Release upstream v1.4.0](https://github.com/meta/zstd/releases/tag/v1.4.0)

```bash
work="$HOME/fitunpack-codec-work"
zstd_source="$work/sources/zstd-1.4.0"
worker_dir="$HOME/.local/libexec/fitunpack-next/zstd-1.4.0"
git clone --branch v1.4.0 --depth 1 https://github.com/meta/zstd.git "$zstd_source"
test "$(git -C "$zstd_source" rev-parse HEAD)" = 83b51e9f886be7c2a4d477b6e7bc6db831791d8d
make -C "$zstd_source/lib" -j2 libzstd.a-mt
mkdir -p "$worker_dir"
cc -O2 -Wall -Wextra -I "$zstd_source/lib" \
  "$HOME/fitunpack/fitunpack/_native/folder_zstd.c" \
  "$zstd_source/lib/libzstd.a" -pthread -o "$worker_dir/fitunpack-folder-zstd"
cp "$zstd_source/LICENSE" "$worker_dir/LICENSE.zstd"
git -C "$zstd_source" rev-parse HEAD > "$worker_dir/REVISION"
(cd "$worker_dir" && sha256sum fitunpack-folder-zstd > SHA256SUMS)
test "$("$worker_dir/fitunpack-folder-zstd" --zstd-version)" = 10400
ln -s "$worker_dir/fitunpack-folder-zstd" "$HOME/.local/bin/fitunpack-folder-zstd"
```

Per riprendere la sola ricostruzione dalla directory degli output già
verificati usare `--postprocess-only`. Le temporanee della patch MKW
risiedono nello stesso filesystem della destinazione e il file finale
viene pubblicato dopo il controllo MD5.
