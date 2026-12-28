# Rapporto extended.9

16 dicembre 2026, WSL2 x86-64. Dati sintetici; nessun archivio reale rieseguito.

## Funzionalità

| Area | Stato | Dettagli |
| --- | --- | --- |
| Worker `fitunpack-recon` 0.2.0, API 1 | Nuovo contratto, usato da `--native` per `precomp` e `pref` | [Contratto](recon-worker.md) |
| PFS0/NSP: lettura, scrittura, verifica, CLI, API, resume, `--export-nsp` | Completo, già presente da extended.7 | [CLI](pfs0-tool.md), [prove](pfs0-validation.md) |
| Percentuali PFS0 di fase, file e totale; JSON Lines | Completo | [Eventi](pfs0-api.md#eventi) |
| `--work-dir` | Già presente; una lettura in meno in extended.9 | [I/O](io-performance.md) |
| `xt` | PARTIALLY_IMPLEMENTED: framing e chunk letterali | [XTool](xtool-families.md) |
| `xt2u` | SYNTHETICALLY_VALIDATED, memoria misurata fino a 600 MiB | [XTool](xtool-families.md#xt2u-su-stream-grandi) |
| `ktsr` | UNSUPPORTED: serve una specifica o un'implementazione autorizzata | [Caso Pokopia](pokopia-case.md) |

## Regressioni

| Prova | Risultato |
| --- | --- |
| Suite di extended.8 prima delle modifiche | 614 superati, 7 saltati |
| Suite di extended.9 dal sorgente, prove grandi e `build_pfs0` inclusi | 653 superati, 1 saltato |
| Suite di extended.9 contro il pacchetto installato | Tutti i test eseguiti superati; 17 hanno richiesto una seconda esecuzione, perché cercano il pacchetto accanto ai test. 8 saltati: mancavano le variabili delle prove facoltative |
| Ripresa tra release, 7↔9 e 8↔9, nei due versi | Completata senza nuova decodifica |

Cambiamenti di comportamento: `precomp` e `pref` non sono più `UNKNOWN`. Dopo una
copia su un altro filesystem il confronto usa il CRC dell'archivio.

## I 7 test saltati

| Test | Categoria | Esito ora |
| --- | --- | --- |
| `test_same_bytes_as_build_pfs0`, 5 casi | OPTIONAL_DEPENDENCY_MISSING: binario di riferimento di switch-tools | Compilato ed eseguito: superati |
| `test_payload_above_4_gib` | Nessun errore: prova su richiesta con `PFS0_TEST_LARGE=1` (la categoria più vicina è TEST_CONFIGURATION_ERROR) | Eseguito: superato |
| `test_each_filesystem_is_checked[same filesystem]` | Nessuna categoria adatta: con un solo filesystem il caso non esiste. Il caso con due filesystem è superato | Resta saltato |

La suite non è stata modificata per ridurre i test saltati.

## Dipendenze del worker

A runtime solo `libc` e `libgcc_s`. Licenze permissive: farc-core MIT o Apache-2.0,
preflate-rs Apache-2.0, zlib Zlib; i testi sono accanto al binario.

## ARM64

```text
ARM64_BUILD: PASS
ARM64_RUNTIME: NOT_TESTED
```

Il worker 0.2.0 compila per `aarch64-unknown-linux-gnu`. Mancano una macchina
ARM64 e un emulatore. Per PFS0 resta la sola prova emulata del
[rapporto PFS0](pfs0-validation.md#matrice-di-compatibilità).

## Blocchi residui

- `xt09` codec 0 senza specifica, codec 1 senza fixture.
- `ktsr`: nessuna implementazione autorizzata. Un archivio che lo usa non è
  estraibile, anche se tutti gli altri stadi lo sono.
- Archivi reali completi e autorizzati per `xt`, `xt2u` e `precomp`.
- Hardware ARM64.
- I backend zlib, preflate-rs e preflate lavorano in memoria, fino a 128 MiB.
