"""Streams written by the original FreeArc encoder from synthetic data."""

import json
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"


def load():
    return json.loads((ROOT / "manifest.json").read_text())["fixtures"]
