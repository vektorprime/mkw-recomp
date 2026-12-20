"""tools/analisis/bin/fncensus.py, the classes of a MKW_FN_CENSUS run, over a census file written here:

- a function in every frame since its first call, once a frame, is step; four calls a frame, xN;
- a function called once (frames_hit == span == 1) is sometimes, not step: start-up code;
- one in a few frames of a long span is sometimes; one never called is never.

Usage: uv run pytest tests/tools/analisis/bin/test_fncensus_classes.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools/analisis/bin"))
import fncensus  # noqa: E402


def test_classes(tmp_path: Path) -> None:
    out = tmp_path / "fncensus.list.out"
    out.write_text(
        "# function\tcalls\tframes_hit\tfirst_frame\tlast_frame\trun_frames\n"
        "main+0x100\t1000\t1000\t0\t999\t1000\n"
        "main+0x200\t4000\t1000\t0\t999\t1000\n"
        "main+0x300\t1\t1\t5\t5\t1000\n"
        "main+0x400\t30\t30\t0\t999\t1000\n"
        "main+0x500\t0\t0\t0\t0\t1000\n"
    )
    got = {fn: k for fn, (k, _, _) in fncensus.classify(out).items()}
    assert got == {"main+0x100": "step", "main+0x200": "xN", "main+0x300": "sometimes",
                   "main+0x400": "sometimes", "main+0x500": "never"}
