"""tools/analisis/bin/frames_merge.py, the classified verdicts checked against the binary, over a model main:

- a TICK on an add w, w, #1 goes in; a TICK on an ldr (what a subagent once returned) does not, with why;
- a LERP whose constant is an ldr from a data word goes in with the binary's value; with another value it does not;
- OUT is left out silently, UNSURE is listed.

Usage: uv run pytest tests/tools/analisis/bin/test_frames_merge.py
"""

from __future__ import annotations

import sqlite3
import struct
import sys
from pathlib import Path

import pytest

pytest.importorskip("capstone")

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools/analisis/bin"))
import frames_merge  # noqa: E402

BASE = 0x7000000000


class Model:
    """What check reads of a main: its image, base, ref table and function bounds."""

    def __init__(self, words: dict[int, int], data: dict[int, float], refs: list[tuple[int, int]]) -> None:
        img = bytearray(0x2000)
        for off, w in words.items():
            img[off : off + 4] = struct.pack("<I", w)
        for off, v in data.items():
            img[off : off + 4] = struct.pack("<f", v)
        self.img, self.base = bytes(img), BASE
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE ref(site INT, func INT, target INT, kind TEXT)")
        self.db.executemany("INSERT INTO ref VALUES (?, 0, ?, 'ldst')", [(BASE + s, BASE + t) for s, t in refs])

    def word(self, off: int) -> int:
        return struct.unpack("<I", self.img[off : off + 4])[0]

    def func(self, off: int) -> tuple[int, int]:
        return 0, 0x1000


M = Model({0x100: 0x11000508, 0x104: 0xB9400C08, 0x108: 0xBD460D08}, {0x160C: 0.1}, [(0x108, 0x160C)])
# add w8, w8, #1; ldr w8, [x0, #0xc]; ldr s8, [x8, #0x60c] reading 0.1 at 0x160c


def test_a_tick_must_be_an_add_of_one() -> None:
    row, why = frames_merge.check(M, ["main+0x100", "TICK", "-", "-", "-", "timer"])
    assert row == ("main+0x100", "tick", "add", "1", "timer") and not why
    row, why = frames_merge.check(M, ["main+0x104", "TICK", "-", "-", "-", "timer"])
    assert row is None and "not an add|sub #1" in why


def test_a_constant_goes_in_with_the_binary_value_only() -> None:
    row, _ = frames_merge.check(M, ["main+0x200", "LERP", "main+0x108", "load", "0.1", "k"])
    assert row and row[:4] == ("main+0x108", "lerp", "load", "0.100000001")
    row, why = frames_merge.check(M, ["main+0x200", "LERP", "main+0x108", "load", "0.2", "k"])
    assert row is None and "the binary has" in why


def test_out_is_silent_and_unsure_is_listed() -> None:
    assert frames_merge.check(M, ["main+0x100", "OUT", "-", "-", "-", "index"]) == (None, "")
    row, why = frames_merge.check(M, ["main+0x100", "UNSURE", "-", "-", "-", "who reads it?"])
    assert row is None and why.startswith("UNSURE")


def test_an_acceleration_of_a_per_step_velocity_goes_in_as_scale2() -> None:
    row, _ = frames_merge.check(M, ["main+0x200", "SCALE2", "main+0x108", "load", "0.1", "v += a; x += v"])
    assert row and row[:4] == ("main+0x108", "scale2", "load", "0.100000001")
