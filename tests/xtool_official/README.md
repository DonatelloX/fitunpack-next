# Streams written by official XTool releases

`input.bin.gz` is content made for this project with `make_input.py`. The
`*.xtl.gz` streams were written from it on 2026-12-16 by the encoders of
<https://github.com/Razor12911/xtool/releases>, under Wine in a sandbox without
network access. Each encoder also restored its own stream to the same bytes.

The Reflate records come from `raw2hif_dll.dll`, a closed-source library inside
those releases. Neither the encoder nor the library is distributed here, and the
tests need neither them nor Wine. See `manifest.json` for versions and arguments.
The libraries must be in the folder of `xtool.exe`: otherwise XTool writes no
Reflate or preflate records and reports no error.
