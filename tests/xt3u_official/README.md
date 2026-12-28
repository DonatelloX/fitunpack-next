# Complete xt3u archives written by official programs

FreeArc 0.67, XTool 0.7.3 and 0.7.9 and SREP 3.93 wrote these archives on 2026-12-16
from content made with `make_input.py`, under Wine in a sandbox without network access.
All three programs come from <https://github.com/Razor12911/xtool/releases> and are not
distributed here. `arc.ini` gave `xtool.exe` the name `xt3u`. FreeArc also tested each
archive with the same programs. `manifest.json` lists the arguments and the hashes.

XTool finds LZ4 blocks without a plugin only if they restore to the size in `s` and
start with a token from F0 to F4. The archives do not use Magic2, whose encoder is not
part of those releases.

`073-lz4hc` holds an LZ4 block with xdelta3 corrections, which only the patched farc reads.
`079-lz4hc` holds the same block with Zstandard corrections.
