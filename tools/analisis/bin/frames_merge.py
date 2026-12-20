#!/usr/bin/env python3
"""Merge hand classifications of per-step counters and constants into recomp/logic-frames-<v>.tsv, checked against
the binary.

Why: fps-libres reads its candidates (perstep.py, filtered by fncensus.py) in batches by subagents, and what comes back
is often wrong without saying so: a TICK on an ldr (main+0x2179460), a smoothing constant "deduced" and not read, the
sweep's site instead of the constant's, a value that differs from the data (10/12/2026, lots b1-c11). This takes their
verdicts and only lets in what the binary confirms; the rest is listed for a second look.

Input: tsv files with header `site	verdict	const_site	kind	value	note` (one row per site):
  TICK                 the site must be an add|adds|sub|subs w, w, #1 or a csinc (logic_steps.py patches those)
  LERP|DECAY|SCALE     const_site is the instruction that makes the constant: fmov (its immediate), load (an ldr
                       s|w from a data page: the ref table's target, or the nearest adrp of its base register before
                       it), checked against value; the row goes in at const_site with the binary's value
  SCALE2               the same, for an acceleration added each step to a per-step velocity (v += a; x += v):
                       the runtime derives it as a * (60/N)^2
  KEEP|OUT             left out; DATA|UNSURE and every failed check are printed
Sites the table already has as `skip` rows (read and left out on purpose: a register with two roles, an order the
rules do not cover) are not merged again.

Usage: uv run tools/analisis/bin/frames_merge.py [--version 190] [--apply] OUT.tsv...
  Without --apply it prints what it would add.
"""

from __future__ import annotations

import argparse
import collections
import struct
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "recomp"))
from logic_steps import Main  # noqa: E402

MD = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
CONST_KINDS = ("fmov", "load")
TICK_MASK, TICK_ADD1 = 0x9FFFFC00, 0x11000400  # add|adds|sub|subs wD, wN, #1
CSINC_MASK, CSINC = 0xFFE00C00, 0x1A800400


def ins(m: Main, off: int) -> tuple[str, str]:
    i = next(MD.disasm_lite(m.img[off : off + 4], m.base + off), None)
    return (i[2], i[3]) if i else ("", "")


def binary_value(m: Main, off: int, kind: str) -> float | None:
    """The constant the binary has at a load's data word or an fmov's immediate."""
    if kind == "fmov":
        mn, op = ins(m, off)
        return float(op.split("#")[1]) if mn == "fmov" and "#" in op else None
    w = m.word(off)
    if (w & 0xFFC00000) not in (0xBD400000, 0xB9400000):  # ldr s|w, [xN, #imm]
        return None
    r = m.db.execute("SELECT target FROM ref WHERE site=?", (m.base + off,)).fetchone()
    if r:
        t = r[0] - m.base
    else:  # a page hoisted into the base register: the nearest adrp of it before the site
        n, lo = (w >> 5) & 0x1F, ((w >> 10) & 0xFFF) * 4
        f0, _ = m.func(off)
        page = None
        for _a, _s, mn, op in MD.disasm_lite(m.img[f0:off], m.base + f0):
            if mn == "adrp" and op.startswith(f"x{n},"):
                page = int(op.split("#")[1], 16)
        if page is None:
            return None
        t = page - m.base + lo
    return struct.unpack("<f", m.img[t : t + 4])[0]


def check(m: Main, row: list[str]) -> tuple[tuple[str, ...] | None, str]:
    """(the table row, "") for a verdict the binary confirms, (None, why) otherwise, (None, "") for one left out."""
    site, verdict, csite, kind, value, note = (row + [""] * 6)[:6]
    v = verdict.strip().upper()
    if v == "TICK":
        w = m.word(int(site.split("+")[1], 16))
        if (w & TICK_MASK) != TICK_ADD1 and (w & CSINC_MASK) != CSINC:
            return None, f"TICK on {' '.join(ins(m, int(site.split('+')[1], 16)))}: not an add|sub #1 or a csinc"
        return (site, "tick", "add", "1", note), ""
    if v in ("LERP", "DECAY", "SCALE", "SCALE2"):
        if kind not in CONST_KINDS or not csite.startswith("main+"):
            return None, f"{v} without a constant's instruction ({csite} {kind})"
        got = binary_value(m, int(csite.split("+")[1], 16), kind)
        try:
            want = float(value)
        except ValueError:
            want = None
        if got is None or want is None or abs(got - want) > 1e-6 * max(1.0, abs(got)):
            return None, f"{v} value {value}, the binary has {got} at {csite} ({kind})"
        return (csite, v.lower(), kind, f"{got:.9g}", f"{note} (from {site})"), ""
    if v in ("KEEP", "OUT"):
        return None, ""
    return None, f"{v}: {note[:150]}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--version", default="190")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    table = ROOT / f"recomp/logic-frames-{a.version}.tsv"
    rows = [ln.split("\t") for ln in table.read_text().splitlines()[1:]]
    have = {r[0] for r in rows}
    skip = {r[0] for r in rows if len(r) > 1 and r[1] == "skip"}
    m = Main(a.version)
    count, new = collections.Counter(), []
    for f in a.files:
        for ln in f.read_text().splitlines()[1:]:
            c = ln.split("\t")
            count[c[1].strip().upper() if len(c) > 1 else "?"] += 1
            if c[0] in skip or (len(c) > 2 and c[2] in skip):
                continue
            row, why = check(m, c)
            if why:
                print(f"{f.name}\t{c[0]}\t{why}")
            if row and row[0] not in have:
                have.add(row[0])
                new.append("\t".join(row))
    print(dict(count), f"{len(new)} new rows for {table.name}", sep="\n")
    if a.apply and new:
        with table.open("a") as fh:
            fh.write("\n".join(new) + "\n")


if __name__ == "__main__":
    main()
