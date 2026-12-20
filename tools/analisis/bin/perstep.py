#!/usr/bin/env python3
"""The census of what counts the game's 1/60 s steps without a time in it: frame timers and per-step smoothing.

Why: at MKW_LOGIC_HZ=N (fps-libres) the game logic runs one step per image. Constants of the step (1/60, 60) follow
N (recomp/logic-steps-<v>.tsv), but code that counts steps without a time runs N/60 fast all the same: a timer that
adds 1 per call and waits for 31 (main+0x1d4e6e0 in 1.9.0), or x += (target - x) * 0.3 every call (main+0x217aa30).
This lists their sites for recomp/logic-frames-<v>.tsv: the add|sub w, w, #1 of a timer (form tick) and the constant
of a smoothing (form lerp). It reads the code only (censuses are static): a linear sweep of each function, so what it
finds is a candidate for a classifier, not a verdict (a loop index compared with a size looks the same as a timer).

What it looks for, inside 24 instructions between a load and a store of the same [base, #offset]:
  tick   a 32-bit field loaded, add|sub #1, stored back, and compared with a constant above 1 just before or after
  lerp   a float field loaded and stored back through fmul/fmadd/fmsub by a constant: an fmov immediate or a float
         loaded from a data page (adrp + ldr); the site is the constant's instruction, with its value
  countdown  a field -1 (sub or subs of its own register) with a branch between it and its store, 4 instructions
         at most: a counter that stops at 0 (subs; b.lt over the store), most often a cooldown
  count  (--counts) a field +1 or -1 and stored back with no compare above 1 nearby: a timer compared in another function, or
         a plain counter (references, items); many, for a filter by what runs once per step (MKW_FN_CENSUS)
and whether the function holds a classified constant site (recomp/logic-steps-<v>.tsv).

Usage: uv run tools/analisis/bin/perstep.py [--version 190] [--jobs N] [--counts] > sites.tsv
  Columns: site, form, function, value (lerp) or the compared constant (tick), field offset, classified (-, STEP...).
  1.9.0: needs build/bindb-190.sqlite and ~/Juegos/mkw-copias/1.9.0 (or MKW_GAME).
"""

import argparse
import os
import re
import sqlite3
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "recomp"))
from nso import Nso  # noqa: E402

VERSIONS = {"100": "1.0.0", "180": "1.8.0", "190": "1.9.0"}
WINDOW = 24
MEM = re.compile(r"^([ws]\d+), \[(x\d+|sp), #(0x[0-9a-f]+|\d+)\]$")
IMM = re.compile(r"#(0x[0-9a-f]+|\d+)$")


def paths(version: str) -> tuple[Path, Path]:
    db = ROOT / ("build/bindb.sqlite" if version == "100" else f"build/bindb-{version}.sqlite")
    game = Path(os.environ.get("MKW_GAME", Path.home() / "Juegos/mkw-copias" / VERSIONS[version]))
    return db, game / "exefs/main"


def scan(args: tuple[str, int, int, bool]) -> list[str]:
    """The candidate sites of functions [lo, hi) of the version's main, as tsv rows."""
    version, lo, hi, counts = args
    db_path, main = paths(version)
    db = sqlite3.connect(db_path)
    base = db.execute("SELECT base FROM module WHERE name='main'").fetchone()[0]
    img = bytes(Nso(str(main)).image)
    funcs = db.execute("SELECT addr, end FROM func WHERE module='main' ORDER BY addr").fetchall()[lo:hi]
    classified: dict[int, str] = {}
    table = ROOT / f"recomp/logic-steps-{version}.tsv"
    if table.exists():
        for line in table.read_text().splitlines()[1:]:
            c = line.split("\t")
            classified[base + int(c[0].split("+")[1], 16)] = c[3]
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    out = []
    for fa, fe in funcs:
        if fe - fa > 0x20000:
            continue
        ins = list(cs.disasm_lite(img[fa - base : fe - base], fa))
        kinds = ",".join(sorted({k for a, k in classified.items() if fa <= a < fe})) or "-"
        loads: dict[str, tuple[str, str, int]] = {}
        consts: dict[str, tuple[int, float]] = {}  # register -> (site, value)
        pages: dict[str, int] = {}
        for i, (addr, _size, m, op) in enumerate(ins):
            regs = op.split(", ")
            mm = MEM.match(op)
            if m == "adrp":
                pages[regs[0]] = int(regs[1].lstrip("#"), 16)
            elif m == "fmov" and "#" in op and regs[0][0] == "s":
                consts[regs[0]] = (addr, float(regs[1].lstrip("#")))
            elif m == "ldr" and mm and regs[0][0] == "s" and mm.group(2) in pages:
                at = pages[mm.group(2)] + int(mm.group(3), 0) - base
                consts[regs[0]] = (addr, struct.unpack("<f", img[at : at + 4])[0])
            elif regs and regs[0] in consts and m not in ("str", "stp", "stur", "fcmp"):
                del consts[regs[0]]
            if m == "ldr" and mm:
                loads[mm.group(1)] = (mm.group(2), mm.group(3), i)
                continue
            if m != "str" or not mm:
                continue
            r, b, o = mm.groups()
            for src, (lb, lo_, li) in list(loads.items()):
                if (lb, lo_) != (b, o) or i - li >= WINDOW:
                    continue
                body = ins[li + 1 : i]
                if r[0] == "w":
                    down = [k for k, x in enumerate(body) if x[2] in ("sub", "subs") and x[3] == f"{src}, {src}, #1"]
                    if down and len(body) - down[0] <= 4 and any(
                            x[2].startswith(("b.", "cb", "tb")) for x in body[down[0] + 1 :]):
                        # a counter that stops at a bound: subs; b.lt over the store (10/12/2026: 319 in 1.9.0,
                        # most of them cooldowns, that the forms below missed: a branch sits before the store)
                        out.append(f"main+{body[down[0]][0] - base:#x}\tcountdown\tmain+{fa - base:#x}\t-\t{o}\t{kinds}")
                        continue
                    step = [x for x in body if x[2] in ("add", "sub") and x[3].endswith("#1")]
                    near = ins[max(li - 2, 0) : i + 6]
                    cmp = [int(IMM.search(x[3]).group(1), 0) for x in near
                           if x[2] == "cmp" and x[3].split(", ")[0] in (r, src) and IMM.search(x[3])]
                    if step and cmp and max(cmp) > 1:
                        out.append(f"main+{step[0][0] - base:#x}\ttick\tmain+{fa - base:#x}\t{max(cmp)}\t{o}\t{kinds}")
                    elif step and counts and b != "sp":
                        out.append(f"main+{step[0][0] - base:#x}\tcount\tmain+{fa - base:#x}\t-\t{o}\t{kinds}")
                elif r[0] == "s":
                    for x in body:
                        if x[2] in ("fmul", "fmadd", "fmsub", "fnmsub"):
                            k = [consts[c] for c in x[3].split(", ")[1:] if c in consts]
                            if k:
                                site, v = k[0]
                                out.append(f"main+{site - base:#x}\tlerp\tmain+{fa - base:#x}\t{v:.9g}\t{o}\t{kinds}")
                                break
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", default="190", choices=VERSIONS)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--counts", action="store_true", help="also fields +/-1 with no compare nearby (form count)")
    a = ap.parse_args()
    db_path, _ = paths(a.version)
    n = sqlite3.connect(db_path).execute("SELECT count(*) FROM func WHERE module='main'").fetchone()[0]
    parts = [(a.version, n * k // (4 * a.jobs), n * (k + 1) // (4 * a.jobs), a.counts) for k in range(4 * a.jobs)]
    seen = set()
    print("site\tform\tfunction\tvalue\tfield\tclassified")
    with ProcessPoolExecutor(a.jobs) as pool:
        for rows in pool.map(scan, parts):
            for row in rows:
                if row.split("\t")[0] not in seen:
                    seen.add(row.split("\t")[0])
                    print(row)


if __name__ == "__main__":
    main()
