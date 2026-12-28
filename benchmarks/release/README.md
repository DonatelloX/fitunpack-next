# Benchmark tra release

Servono `srep`, `farc`, due release installate e circa 5 GB liberi. La directory
di lavoro deve stare su ext4; il caso NTFS usa `/mnt/d/.fitunpack-bench`, che
viene eliminata alla fine.

```bash
work="$HOME/fitunpack-bench"; mkdir -p "$work/repack"
python3 gen.py "$work/raw.bin" 1024
srep -m3 "$work/raw.bin" "$work/raw.srep"
python3 mkarc.py "$work/raw.srep" "$work/raw.bin" srep:m3 "$work/repack/fg-01.bin"
touch "$work/repack/setup.exe"
python3 bench.py "$work" result.json old=/release/a/bin/python new=/release/b/bin/python
```

Solo le etichette che iniziano con `new` eseguono anche il caso `--work-dir`.
