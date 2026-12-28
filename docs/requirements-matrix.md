# Matrice dei requisiti, ciclo extended.6

Gli stati indicano la prova più forte disponibile. I moduli sono in `fitunpack/`.

| Requisito | Stato | Moduli e test | Limite residuo | Priorità |
| --- | --- | --- | --- | --- |
| Profili già validati (MKW, Odyssey) | REAL_SAMPLE_VALIDATED | `native.py`, `reconstruct.py` | Prove reali con extended.4, non ripetute | Alta |
| Ripresa, pubblicazione atomica, lock | REGRESSION_VALIDATED | `workspace.py`, `test_interrupt.py`, `test_work_dir.py` | Riavvio di WSL2 non provato | Media |
| `--work-dir` e stima per filesystem | SYNTHETICALLY_VALIDATED | `workspace.py`, `space.py`, `test_work_dir.py` | La ricostruzione finale usa ancora l'output | Media |
| Cleanup su uno o due filesystem | SYNTHETICALLY_VALIDATED | `cleanup.py`, `test_cleanup.py` | Mai eseguito su alberi reali | Media |
| `--ram-limit-mb` globale | SYNTHETICALLY_VALIDATED | `resources.py` | Richiede systemd utente. Non adatta il carico, ferma il worker che eccede. Un farc fermato così può lasciare `farc_srep_spill_*` in `/tmp`, da rimuovere a mano | Bassa |
| `--threads` per farc | IMPLEMENTED | `native.py`, `cli.py` | Effetto sulle prestazioni non misurato | Bassa |
| `--jobs`, più archivi in parallelo | NOT_IMPLEMENTED | | Il disco è già il limite e farc usa più thread | Bassa |
| `--io-mode` | NOT_IMPLEMENTED | | Nessun vantaggio misurato dai buffer | Bassa |
| Backend diverso per singolo stadio | NOT_IMPLEMENTED | | La CLI farc lavora per archivio: serve un binario su `farc-core` | Media |
| Timeout Magic2 durante la pausa | SYNTHETICALLY_VALIDATED | `_native/magic2.cpp` | Manca un payload Magic2 autorizzato | Media |
| Pausa con decoder reali | SYNTHETICALLY_VALIDATED | `pause.py` | farc e `srep` su dati sintetici | Bassa |
| `xt`, `xt2u` | SYNTHETICALLY_VALIDATED | [Famiglie XTool](xtool-families.md) | Nessun archivio reale completo | Media |
| Rapporto su tutti i metodi e preflight prima dell'MD5 | SYNTHETICALLY_VALIDATED | `compatibility.py`, `cli.py`, `test_preflight.py` | Incluso in extended.7 (costruita e installata, launcher ancora su extended.6) | Media |
| Record Reflate | SYNTHETICALLY_VALIDATED | `test_xtool_official.py` | Dati dell'encoder ufficiale; nessun archivio reale | Bassa |
| `ktsr` | UNSUPPORTED | `compatibility.py` | Trasformazione con chiavi | |
| Test Rust `pcf/*` | REGRESSION_VALIDATED | Suite farc | Riferimenti generati da Precomp 0.4.8 | |
| Test Rust `patches/*` | BLOCKED | Suite farc | Servono `old.bin` e `new.bin` dell'autore | Bassa |
| Esportazione PFS0/NSP | Fuori da questo ciclo | | Modulo `pfs0tool/`, sviluppato separatamente e assente dalla wheel extended.6. Vedere [validazione](pfs0-validation.md) | |

## Regressioni

Nessuna rilevata dalla suite e dalle prove sintetiche. I profili reali non sono
stati rieseguiti. `--work-dir` con farc richiede più tempo e più disco:
vedere i [benchmark](next-validation.md#benchmark-extended5-e-extended6).

## Per il prossimo agente

1. Rieseguire MKW e Odyssey con la release installata, controllando lo spazio.
2. Provare `--cleanup` su una copia di un albero reale.
3. Verificare la ripresa dopo `wsl --shutdown`.
4. Ripetere i benchmark a macchina scarica, con almeno cinque ripetizioni.
5. Valutare un binario su `farc-core` solo se la selezione per stadio serve a un
   profilo concreto.
