"""tools/analisis/bin/perstep.py, the census of what counts the logic's steps without a time, over a model main (ARM64
words encoded here) and symbol database:

- a field loaded, +1 and stored back, compared with 31, is a tick at its add (a timer of 31 frames);
- x += (target - x) * k with k loaded from a data page is a lerp at k's load, with k's value;
- a counter compared only with 1 and a field scaled by another field are neither;
- a field -1 by subs with a b.lt over its store is a countdown (a counter that stops at 0).

perstep.py is run from its text with __file__ in the repo, so a copy with a fix undone (tools/tests/undo_fix.py) is
what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_perstep.py
"""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("capstone")

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/perstep.py"
BASE = 0x8000000
RET = 0xD65F03C0
DATA = 0x1000  # a data page at BASE + 0x1000 holding 0.3 at +0x688

TIMER = [0xB9404008, 0x11000508, 0xB9004008, 0x71007D1F, RET]  # ldr w8, [x0, #0x40]; add #1; str; cmp w8, #31
FLAG = [0xB9404008, 0x11000508, 0xB9004008, 0x7100051F, RET]  # the same compared with 1
LERP = [0xBD416400, 0xB0000008, 0xBD468902, 0xBD400021, 0x1E203821, 0x1F020020, 0xBD016400, RET]
# ldr s0, [x0, #0x164]; adrp x8, data; ldr s2, [x8, #0x688]; ldr s1, [x1]; fsub s1, s1, s0;
# fmadd s0, s1, s2, s0; str s0, [x0, #0x164]
COUNTDOWN = [0xB9404008, 0x71000508, 0x5400004B, 0xB9004008, RET]  # ldr; subs w8, w8, #1; b.lt +8; str w8, [x0, #0x40]
SCALE = [0xBD416400, 0xBD400022, 0x1E220800, 0xBD016400, RET]  # ldr s0; ldr s2, [x1]; fmul s0, s0, s2; str s0


@pytest.fixture
def perstep(tmp_path: Path) -> tuple[ModuleType, dict[str, int]]:
    funcs = {"timer": TIMER, "flag": FLAG, "lerp": LERP, "scale": SCALE, "countdown": COUNTDOWN}
    img, at = b"", {}
    for f, words in funcs.items():
        at[f] = BASE + len(img)
        img += b"".join(struct.pack("<I", w) for w in words)
    img = img.ljust(DATA, b"\0") + b"\0" * 0x688 + struct.pack("<f", 0.3)
    db = tmp_path / "db.sqlite"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE module (name TEXT, base INTEGER)")
        c.execute("CREATE TABLE func (addr INTEGER, end INTEGER, module TEXT)")
        c.execute("INSERT INTO module VALUES ('main', ?)", (BASE,))
        c.executemany("INSERT INTO func VALUES (?, ?, 'main')", [(at[f], at[f] + 4 * len(w)) for f, w in funcs.items()])
    c.close()
    mod = ModuleType("perstep_under_test")
    mod.__file__ = str(SOURCE)
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    mod.paths = lambda version: (db, tmp_path / "main")
    mod.Nso = lambda path: SimpleNamespace(image=img)
    return mod, {f: a - BASE for f, a in at.items()}


def test_a_timer_and_a_smoothing(perstep: tuple[ModuleType, dict[str, int]]) -> None:
    mod, at = perstep
    rows = [r.split("\t") for r in mod.scan(("990", 0, 10, False))]
    assert [r[:5] for r in rows] == [
        [f"main+{at['timer'] + 4:#x}", "tick", f"main+{at['timer']:#x}", "31", "0x40"],
        [f"main+{at['lerp'] + 8:#x}", "lerp", f"main+{at['lerp']:#x}", "0.300000012", "0x164"],
        [f"main+{at['countdown'] + 4:#x}", "countdown", f"main+{at['countdown']:#x}", "-", "0x40"],
    ]


def test_counts_without_a_compare(perstep: tuple[ModuleType, dict[str, int]]) -> None:
    mod, at = perstep
    forms = {r.split("\t")[0]: r.split("\t")[1] for r in mod.scan(("990", 0, 10, True))}
    assert forms[f"main+{at['timer'] + 4:#x}"] == "tick"
    assert forms[f"main+{at['flag'] + 4:#x}"] == "count"  # compared only with 1: a count, not a timer
