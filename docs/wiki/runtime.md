# Runtime and resume

## Resume data

Resume data lives in `<output>/.fitunpack-native`, or under `--work-dir`. Each
archive has a folder named after its identity: resolved path, size, modification
time, setup SHA-256 and destination subdirectory. `--external` is separate and
records completed archives in `.fitunpack-state.json`.

| Name | Content |
| --- | --- |
| `lock` | `flock` held for the whole run |
| `owner.json` | In an archive folder, its identity and metadata digest. In a separate work folder, the output it belongs to |
| `block-*-stage-*.bin` and `.complete` | Last completed native stage |
| `verified/` | Tree whose file CRCs all matched |
| `complete.json` | Written last. Without it, `verified/` is partial |
| `helpers-*` | Installer helpers, shared by all archives |
| `cleanup.json` | Archives whose resume data `--cleanup` deleted |

farc resumes between verified archives. The native pipeline also resumes from the
last completed stage.

Invariants:

- A checkpoint whose archive identity or metadata digest differs is decoded again.
- Scratch and a partial `verified/` are removed only while the lock is held. A
  filesystem without `flock` never qualifies.
- Decoded stage files are deleted once the verified tree is complete, because they
  hold the same bytes. `--keep-intermediate` keeps every stage.
- `storing` blocks are read in place from the archive.

## Publication

[workspace.py](../../fitunpack/workspace.py) publishes with hard links, or with a
copy that is read back when links are unavailable.

- An existing file with different content is never overwritten.
- A resumed file that shares its inode with the output is checked against the archive
  CRC. Comparing the two names would compare a file to itself.
- The output may not contain a source file, and archive entries may not use names that
  start with `.fitunpack`. [safety.py](../../fitunpack/safety.py) enforces both.

## Disk and memory

- [space.py](../../fitunpack/space.py) estimates output and peak from the archive
  metadata. The run stops if the output cannot fit and warns if only the peak does not.
- `--work-dir DIR` (or `work_dir` in the configuration) moves resume data and scratch
  to a folder private to each output. It must be outside the output and repack
  folders. The output keeps `.fitunpack-native` for its lock and cleanup record, and
  both folders are locked. It keeps resume data on ext4; it does not make runs faster.
  See [I/O performance](../io-performance.md).
- `--ram-limit-mb MIB` runs fitunpack and its workers again in a systemd scope with a
  cgroup v2 limit. The farc SREP budget becomes half of it, unless
  `--farc-ram-limit-mb` is given. That option covers only the SREP history, not all
  the memory of farc. One LOLZ (`magic2`) worker can hold a 512 MiB chunk.
- `--threads` also limits the LOLZ and XTool pools of farc, which ignore farc's own
  `--threads`.

## Progress

[progress.py](../../fitunpack/progress.py) samples child processes through
`/proc/<pid>/io`. A stage stays at or below 99% until it ends. The percentage uses the
output size when known and otherwise the input read.

## Pause and cancellation

`--interactive-pause` needs a Linux terminal. **P** pauses or resumes the whole process
group, which keeps its memory and temporary files.

- Decoder time limits count active time only
  ([process.py](../../fitunpack/process.py)). The Magic2 worker also has a 24-hour
  CPU-time limit, which does not elapse during a pause.
- **Ctrl+C** cancels the group even while paused. It has 10 seconds to remove its
  scratch, then it is killed. A second Ctrl+C skips the wait.
- Run the same command again to resume from the checkpoints.
