"""Find a function of one game version in another: its twin, by the code with the address-dependent fields masked.

Why: every address the PLANs and censuses give is of the version they were measured on (most of 1.0.0), and an update
reorders main's functions but mostly keeps their code. port_check.py checks a port whose addresses someone already
found; this finds them: fps-libres moved its 1.0.0 census (the step record's dispatchers, the 1/60 sites) to 1.9.0.

How: each function's words with the PC-relative fields cleared (B, BL, B.cond, CBZ/CBNZ, TBZ/TBNZ, ADR/ADRP, LDR
literal) and the 12-bit offset of loads, stores and ADD immediates cleared too (an ADRP's partner names a new
address); a twin is a function of the other version with the same length whose masked words match. Exact matches
first (several when the code is duplicated: "ambiguous"); else the same-length function with the most equal words,
given with its share). Between 1.0.0 and 1.8.0 the compiler moved code around and functions grew or shrank by a few
instructions: without a same-length match, the functions within 15 % of the length whose first 16 words mostly match
are compared as sequences (difflib), and the best above --min wins, "ambiguous" when a second one is as good.

Usage: uv run tools/analisis/bin/twin.py ADDR... [--from 100] [--to 190] [--min 0.9]
  ADDR: main+0xOFF (an address inside a function finds the function's twin and the same offset in it), or @FILE.
  Versions by number: 100 is build/bindb.sqlite and ~/Juegos/mkw-copias/1.0.0, 180 and 190 build/bindb-<n>.sqlite and
  their copies (MKW_COPIES for another folder).
Prints one line per address: old, new (or "none"/"ambiguous: N"), match share.
"""

import argparse
import difflib
import os
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "recomp"))
from nso import Nso  # noqa: E402

COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
# (mask, value, bits to clear) of each address-dependent encoding
MASKS = [
    (0x7C000000, 0x14000000, 0x03FFFFFF),  # B, BL: imm26
    (0xFF000010, 0x54000000, 0x00FFFFE0),  # B.cond: imm19
    (0x7E000000, 0x34000000, 0x00FFFFE0),  # CBZ, CBNZ: imm19
    (0x7E000000, 0x36000000, 0x0007FFE0),  # TBZ, TBNZ: imm14
    (0x1F000000, 0x10000000, 0x60FFFFE0),  # ADR, ADRP: immlo, immhi
    (0x3B000000, 0x18000000, 0x00FFFFE0),  # LDR literal: imm19
    (0x3B000000, 0x39000000, 0x003FFC00),  # LDR/STR unsigned offset: imm12 (an ADRP's :lo12:)
    (0x7F800000, 0x11000000, 0x003FFC00),  # ADD immediate: imm12 (an ADRP's :lo12:)
]


def version_paths(n: int) -> tuple[Path, Path]:
    name = {100: "1.0.0", 180: "1.8.0", 190: "1.9.0"}[n]
    db = ROOT / ("build/bindb.sqlite" if n == 100 else f"build/bindb-{n}.sqlite")
    return db, COPIES / name / "exefs/main"


class Version:
    """One version's main: masked words and functions, indexed by length and by masked code."""

    def __init__(self, n: int) -> None:
        db, exe = version_paths(n)
        if not db.exists():
            sys.exit(f"{db} missing: uv run tools/analisis/bin/bindb.py (see its README row)")
        c = sqlite3.connect(db)
        self.base = c.execute("select base from module where name='main'").fetchone()[0]
        self.funcs = c.execute("select addr, end from func where module='main' order by addr").fetchall()
        self.starts = np.array([f[0] for f in self.funcs])
        img = bytes(Nso(str(exe)).image)
        w = np.frombuffer(img[: len(img) // 4 * 4], dtype="<u4").copy()
        for mask, value, clear in MASKS:
            w[(w & mask) == value] &= ~np.uint32(clear)
        self.words = w
        self.by_len: dict[int, list[int]] = defaultdict(list)
        self.by_code: dict[bytes, list[int]] = defaultdict(list)
        for a, e in self.funcs:
            if e > a:
                self.by_len[e - a].append(a)
                self.by_code[self.code(a, e)].append(a)

    def code(self, a: int, e: int) -> bytes:
        return self.words[(a - self.base) // 4 : (e - self.base) // 4].tobytes()

    def func_of(self, a: int) -> tuple[int, int] | None:
        k = int(np.searchsorted(self.starts, a, side="right")) - 1
        return self.funcs[k] if k >= 0 and self.funcs[k][1] > a else None


def twin(old: Version, new: Version, a: int, least: float) -> tuple[str, float]:
    fo = old.func_of(a)
    if not fo:
        return "not in a function", 0.0
    f, e = fo
    inside = a - f
    exact = new.by_code.get(old.code(f, e), [])
    if len(exact) == 1:
        return f"main+{exact[0] + inside - new.base:#x}", 1.0
    if exact:
        return f"ambiguous: {len(exact)}", 1.0
    mine = np.frombuffer(old.code(f, e), dtype="<u4")
    best, share = None, 0.0
    for c in new.by_len.get(e - f, []):
        s = float(np.mean(np.frombuffer(new.code(c, c + e - f), dtype="<u4") == mine))
        if s > share:
            best, share = c, s
    if best is not None and share >= least:
        return f"main+{best + inside - new.base:#x}", share
    return fuzzy(new, mine, inside, least)


def fuzzy(new: Version, mine: np.ndarray, inside: int, least: float) -> tuple[str, float]:
    """The function whose masked words are the most similar sequence, among those of a close length and prologue."""
    n, head = len(mine) * 4, min(16, len(mine))
    scored = []
    for length, cands in new.by_len.items():
        if not 0.85 * n <= length <= 1.15 * n:
            continue
        for c in cands:
            theirs = np.frombuffer(new.code(c, c + length), dtype="<u4")
            if np.mean(theirs[:head] == mine[:head]) < 0.5:
                continue
            sm = difflib.SequenceMatcher(None, mine.tolist(), theirs.tolist(), autojunk=False)
            scored.append((sm.ratio(), c, sm))
    scored.sort(key=lambda t: -t[0])
    if not scored or scored[0][0] < least:
        return "none", scored[0][0] if scored else 0.0
    ratio, c, sm = scored[0]
    if len(scored) > 1 and scored[1][0] >= ratio - 0.01:
        return f"ambiguous: {sum(1 for s in scored if s[0] >= ratio - 0.01)}", ratio
    # the same instruction in the new function: through the matching blocks, else the nearest one before it
    k = inside // 4
    at = next((b + k - a for a, b, size in sm.get_matching_blocks() if a <= k < a + size), None)
    if at is None:
        at = max((b + size - 1 for a, b, size in sm.get_matching_blocks() if size and a + size - 1 < k), default=0)
        return f"main+{c + 4 * at - new.base:#x} (near)", ratio
    return f"main+{c + 4 * at - new.base:#x}", ratio


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("addrs", nargs="+", help="main+0xOFF or @FILE")
    ap.add_argument("--from", dest="old", type=int, default=100)
    ap.add_argument("--to", dest="new", type=int, default=190)
    ap.add_argument("--min", type=float, default=0.9, help="least share of equal words for an inexact twin")
    a = ap.parse_args()
    words = []
    for s in a.addrs:
        words += Path(s[1:]).read_text().split() if s.startswith("@") else [s]
    old, new = Version(a.old), Version(a.new)
    for w in words:
        if not w.startswith("main+"):
            continue
        found, share = twin(old, new, old.base + int(w.split("+")[1], 16), a.min)
        print(f"{w}\t{found}\t{share:.2f}")


if __name__ == "__main__":
    main()
