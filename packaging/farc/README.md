# farc patches

Both apply to revision `3ab222bc15e76434c08d64413d7edbf4e957ebc1`.

| Patch | Effect |
| --- | --- |
| `hdiff-test-tag.patch` | Test helper only |
| `xtl0-generations.patch` | Reads XTL0 streams of XTool 0.4 to 0.7.3, not only 0.7.9, with their xdelta3 corrections |

```bash
git apply xtl0-generations.patch   # also needs brotli/dictionary.bin, see rust/prepare.sh
cargo build --release --locked -p farc
```

`fitunpack/native.py` records the SHA-256 of the build that was tested.
