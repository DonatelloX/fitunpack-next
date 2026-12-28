# Prestazioni di I/O: ext4 e NTFS tramite DrvFS

Misure del 15-16 dicembre 2026 su WSL2, 4 CPU, 7,6 GiB di RAM. Archivio sintetico
`srep:m3` da 256 MiB in uscita. [Script](../benchmarks/io_matrix.py), dati grezzi
[extended.8](../benchmarks/release/io-extended.8.json) e
[extended.9](../benchmarks/release/io-extended.9.json), con CPU, RSS e attesa di I/O.

## Directory

| Uso | Dove |
| --- | --- |
| Input | La cartella del repack, mai modificata |
| Scratch, checkpoint e albero verificato | `--work-dir`, altrimenti `.fitunpack-native` nell'output |
| Staging della pubblicazione | Accanto al file finale, solo se la copia è necessaria |
| Output finale | `-o` |

## extended.8, secondi fino al completamento di `sync`

Due ripetizioni. Tutti gli output di estrazione e copia sono identici all'originale.

| Lavoro | ext4→ext4 | ext4→NTFS | NTFS→ext4 | NTFS→NTFS |
| --- | ---: | ---: | ---: | ---: |
| Copia semplice | 11,3 / 6,2 | 5,0 / 4,6 | 6,6 / 5,4 | 5,9 / 7,2 |
| farc | 8,0 / 6,2 | 7,2 / 7,4 | 6,8 / 7,0 | 28,4 / 9,9 |
| farc, `--work-dir` ext4 | | 13,2 / 16,9 | | 20,7 / 12,6 |
| native | 13,1 / 8,8 | 11,6 / 19,4 | 9,0 / 8,6 | 14,5 / 14,7 |
| native, `--work-dir` ext4 | | 16,0 / 12,0 | | 16,0 / 16,7 |
| `pfs0-tool create` | 13,4 / 11,5 | 9,7 / 10,5 | 10,5 / 10,9 | 18,4 / 10,5 |

## Passaggi sui dati

I tempi oscillano fino a quasi 3 volte tra due esecuzioni uguali; i byte no. Il
costo che dipende dal programma è il numero di passaggi.

| Lavoro | Letti MiB | Scritti MiB | Picco disco MiB | Passaggi |
| --- | ---: | ---: | ---: | --- |
| farc | 337 | 256 | 256 | Archivio per MD5 e per decodifica; una scrittura |
| native | 745 | 418 | 418 | In più: copia dell'input per `srep` e rilettura per i CRC |
| farc, `--work-dir` su altro disco, extended.8 | 1105 | 512 | 512 | In più: copia, rilettura della copia e della sorgente |
| farc, `--work-dir` su altro disco, extended.9 | **849** | 512 | 512 | In più: copia e rilettura della copia |
| `pfs0-tool create` | 514 | 256 | 256 | Sorgenti, scrittura, rilettura di verifica |

- **Collo di bottiglia.** È il disco. La copia semplice verso NTFS raggiunge
  36-56 MiB/s e farc verso NTFS con input su ext4 circa 35. La CPU di farc è 2-3
  secondi.
- **Correzione in extended.9.** Con `--work-dir` su un altro filesystem la copia
  pubblicata si confronta con il CRC dell'archivio, invece di rileggere anche la
  sorgente: 256 MiB letti in meno, cioè una volta la dimensione dell'output. Le
  prove di extended.9 sono avvenute con altri processi attivi: non dimostrano un
  guadagno di tempo.
- **Copia per `srep`.** Non eliminabile: `srep` cerca un footer alla fine del file
  e rifiuta una pipe.
- **Consiglio.** Su un solo disco fisico `--work-dir` non accelera: aggiunge una
  copia e raddoppia il picco di spazio. Serve a tenere i dati di ripresa su ext4.

```bash
python3 benchmarks/io_matrix.py risultato.json --ext4 "$HOME/bench" --ntfs /mnt/d \
  etichetta="$HOME/.local/share/fitunpack-next/releases/1.0.0+extended.9/bin/python"
```
