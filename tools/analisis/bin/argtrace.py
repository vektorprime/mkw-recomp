"""Follow a pointer argument and the values loaded from it across functions: a static census of a value's consumers.

Why: fields.py follows a pointer inside one function, so a consumer that receives the value as an argument only shows
up as a caller. Some values travel by argument through several levels and through virtual calls: the ModuleSystem's
step record {+0 f32 seconds, +4 f32 60 Hz frames, +8 u32 interval} reaches each module as a stack copy passed to
vtable slot 30 (fps-libres, 10/12/2026: 130 functions, 5 levels deep, behind 37 indirect calls). Censuses are static,
never from a run (a run only sees what it executes).

How: a linear sweep of each function (control-flow-insensitive, like fields.py) tags registers holding the pointer (P)
or a value loaded from one of the --field offsets (V); tags survive register copies and stack spills and die when the
register is redefined or a call clobbers x0-x18. Callees get the tags of their argument registers (BL and tail B).
Indirect calls through `this`'s vtable resolve through the vtable columns of the seed's class (--this-slot), and those
through a singleton (an instance loaded from a global) through the vtable columns its creator's constructor stores;
the rest are reported as unresolved. Pointers stored into other objects are reported (STORE) but not followed.

Usage: uv run tools/analisis/bin/argtrace.py SEED... [--reg x1] [--field 8] [--this-slot 0xf0] [--depth 8]
                                             [--json OUT] [--db DB] [--exefs DIR]
  SEED: main+0xOFF (or a file of them, one per line, with @FILE); the pointer is in --reg at its entry.
  --this-slot OFF: x0 of each seed is an object whose vtable holds the seed at byte offset OFF (resolves this->vcall).
  1.9.0: --db build/bindb-190.sqlite --exefs ~/Juegos/mkw-copias/1.9.0/exefs
Prints per function its accesses through P (offset, size, load or store), the uses of V (compare, add, loop counter,
convert) and the indirect calls left unresolved; --json writes the whole walk.
"""

import argparse
import json
import os
import sqlite3
import sys
from collections import deque
from pathlib import Path

import numpy as np
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "recomp")]
from fields import CLOBBER, reg64  # noqa: E402
from nso import Nso  # noqa: E402

ARGS = [f"x{i}" for i in range(8)]
CMP = ("cmp", "cmn", "tst", "ccmp", "ccmn", "cbz", "cbnz", "tbz", "tbnz", "fcmp")
# arithmetic whose result still carries the value (a count, a shifted or masked copy)
CARRY = {
    "add",
    "sub",
    "lsl",
    "lsr",
    "asr",
    "sxtw",
    "uxtw",
    "mul",
    "madd",
    "msub",
    "cneg",
    "neg",
    "csel",
    "csinc",
    "cinc",
    "orr",
    "and",
    "eor",
    "mvn",
    "ubfx",
    "ubfiz",
    "bfi",
    "bfxil",
    "smull",
    "umull",
}
SIZE = {"x": 8, "d": 8, "q": 16, "w": 4, "s": 4, "h": 2, "b": 1}


class Bin:
    """main's code and the binary database: functions, vtable columns, singleton creators."""

    def __init__(self, db: Path, exefs: Path) -> None:
        self.db = sqlite3.connect(db)
        self.base = self.db.execute("select base from module where name='main'").fetchone()[0]
        self.img = bytes(Nso(str(exefs / "main")).image)
        self.funcs = self.db.execute("select addr,end from func where module='main' order by addr").fetchall()
        self.starts = np.array([f[0] for f in self.funcs])
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.cs.detail = True
        self.cache: dict[int, list] = {}
        self.new = {a for (a,) in self.db.execute("select addr from func where name like 'operator new%'")}
        self.cols = {r[0] for r in self.db.execute("select distinct vtable from fptr")}
        self.singletons: dict[tuple, list[int]] = {}

    def func_of(self, a: int) -> tuple[int, int] | None:
        k = int(np.searchsorted(self.starts, a, side="right")) - 1
        return self.funcs[k] if k >= 0 and self.funcs[k][1] > a else None

    def insns(self, f0: int, f1: int) -> list:
        if f0 not in self.cache:
            self.cache[f0] = list(self.cs.disasm(self.img[f0 - self.base : f1 - self.base], f0))
        return self.cache[f0]

    def cols_of(self, fa: int) -> set[int]:
        """vtable columns a function (a constructor) references."""
        return {t for (t,) in self.db.execute("select target from ref where func=?", (fa,)) if t in self.cols}

    def slot_targets(self, cols, off: int) -> set[int]:
        out = set()
        for c in cols:
            r = self.db.execute("select target from fptr where slot=?", (c + off,)).fetchone()
            if r:
                out.add(r[0])
        return out

    def seed_cols(self, f: int, off: int) -> tuple[int, ...]:
        q = "select vtable from fptr where target=? and slot-vtable=?"
        return tuple(r[0] for r in self.db.execute(q, (f, off)))

    def singleton(self, key: tuple) -> list[int]:
        """vtable columns of the instance stored in the global key=(style, addr): its creator's `new` + constructor."""
        if key in self.singletons:
            return self.singletons[key]
        style, addr = key
        cand: set[int] = set()
        q = "select distinct func from ref where target between ? and ?"
        for (fa,) in self.db.execute(q, (addr, addr + 7)).fetchall():
            fo = self.func_of(fa)
            if not fo:
                continue
            code, s = self.insns(*fo), {}
            for i, ins in enumerate(code):
                nw = sym_step(ins, s)
                if ins.mnemonic == "str" and len(ins.operands) == 2 and ins.operands[1].type == ARM64_OP_MEM:
                    mm = ins.operands[1].mem
                    sb = s.get(reg64(ins.reg_name(mm.base)))
                    if sb and (
                        (sb[0] == style and sb[1] == addr and mm.disp == 0)
                        or (style == "gaddr" and sb[0] == "page" and sb[1] + mm.disp == addr)
                    ):
                        cand |= self._stored_from(code, i, reg64(ins.reg_name(ins.operands[0].reg)))
                s.update(nw)
        self.singletons[key] = sorted(cand)
        return self.singletons[key]

    def _stored_from(self, code: list, i: int, xk: str) -> set[int]:
        """The vtable columns of the object in xk at code[i]: the call that returned it, or the constructor after new."""
        for j in range(i - 1, -1, -1):
            pj = code[j]
            if pj.mnemonic == "bl" and xk == "x0":
                return self.cols_of(pj.operands[0].imm)
            if not (pj.mnemonic == "mov" and reg64(pj.reg_name(pj.operands[0].reg)) == xk):
                continue
            if not (pj.operands[1].type == ARM64_OP_REG and reg64(pj.reg_name(pj.operands[1].reg)) == "x0"):
                return set()
            for k in range(j - 1, -1, -1):
                if code[k].mnemonic != "bl":
                    continue
                t0 = code[k].operands[0].imm
                if t0 in self.new:  # x = new(...); ctor(x): the constructor is the next call
                    ctor = next((c for c in code[j + 1 :] if c.mnemonic == "bl"), None)
                    return self.cols_of(ctor.operands[0].imm) if ctor else set()
                got = self.cols_of(t0)  # a factory: its columns, else those of what it calls
                for (c2,) in (
                    self.db.execute("select distinct target from call where caller=?", (t0,)) if not got else ()
                ):
                    got |= self.cols_of(c2)
                return got
            return set()
        return set()


def sym_step(ins, s: dict) -> dict:
    """Where a register's value comes from (globals, singletons, their vtables and slots, this's vtable)."""
    m, ops = ins.mnemonic, ins.operands
    mem = [o for o in ops if o.type == ARM64_OP_MEM]
    new: dict = {}
    if m == "adrp":
        new[reg64(ins.reg_name(ops[0].reg))] = ("page", ops[1].imm)
    elif m == "add" and len(ops) == 3 and ops[2].type == ARM64_OP_IMM:
        src = s.get(reg64(ins.reg_name(ops[1].reg)), ("",))
        if src[0] == "page":
            new[reg64(ins.reg_name(ops[0].reg))] = ("gaddr", src[1] + ops[2].imm)
    elif mem and m == "ldr" and not ins.writeback and ins.reg_name(ops[0].reg)[0] == "x":
        d = mem[0].mem.disp
        sb = s.get(reg64(ins.reg_name(mem[0].mem.base)), ("",))
        dst = reg64(ins.reg_name(ops[0].reg))
        if sb[0] == "page":
            new[dst] = ("got", sb[1] + d)
        elif sb[0] in ("got", "gaddr") and d == 0:
            new[dst] = ("inst", sb[0], sb[1])
        elif sb[0] == "inst" and d == 0:
            new[dst] = ("vt", sb[1], sb[2])
        elif sb[0] == "vt":
            new[dst] = ("fn", sb[1], sb[2], d)
        elif sb[0] == "this" and d == 0:
            new[dst] = ("thisvt",)
        elif sb[0] == "thisvt":
            new[dst] = ("thisfn", d)
    elif m == "mov" and len(ops) == 2 and ops[1].type == ARM64_OP_REG and reg64(ins.reg_name(ops[1].reg)) in s:
        new[reg64(ins.reg_name(ops[0].reg))] = s[reg64(ins.reg_name(ops[1].reg))]
    return new


def access_size(m: str, reg: str) -> int:
    if m.startswith(("ldrb", "ldrsb", "strb")):
        return 1
    if m.startswith(("ldrh", "ldrsh", "strh")):
        return 2
    return SIZE.get(reg[0], 8)


def analyse(b: Bin, f0: int, f1: int, init: dict, fields: set[int]) -> tuple[list, list, list]:
    """One function: its events (P accesses, V uses, stores of P or V), direct calls and indirect calls with tags."""
    t, s, spill = dict(init), {}, {}
    for r, k in init.items():
        if k == "T":
            s[r] = ("this",)
    ev, calls, virt = [], [], []
    for ins in b.insns(f0, f1):
        m, ops = ins.mnemonic, ins.operands
        mem = [o for o in ops if o.type == ARM64_OP_MEM]
        regs = [o for o in ops if o.type == ARM64_OP_REG]
        new_t: dict = {}
        new_s = sym_step(ins, s)
        if m in ("blr", "br", "braa") and ops and ops[0].type == ARM64_OP_REG:
            tagged = {i: t[a] for i, a in enumerate(ARGS) if t.get(a) in ("P", "V")}
            if tagged:
                sf = s.get(reg64(ins.reg_name(ops[0].reg)))
                virt.append((ins.address, sf if sf and sf[0] in ("fn", "thisfn") else ("unknown",), tagged))
        if mem and not ins.writeback and m.startswith(("ld", "st")) and not m.startswith(("ldx", "stx", "lda", "stl")):
            base, d = reg64(ins.reg_name(mem[0].mem.base)), mem[0].mem.disp
            names = [ins.reg_name(o.reg) for o in regs]
            n = 2 if m in ("ldp", "stp", "ldpsw") else 1
            if base in ("sp", "x29"):  # spills and reloads keep their tag
                for i, o in enumerate(regs[:n]):
                    r = reg64(ins.reg_name(o.reg))
                    if m.startswith("st") and t.get(r):
                        spill[(base, d + 8 * i)] = t[r]
                    elif m.startswith("ld") and spill.get((base, d + 8 * i)):
                        new_t[r] = spill[(base, d + 8 * i)]
            elif t.get(base) == "P":
                sz = access_size(m, names[0])
                ev.append((ins.address, "P", f"{m} {','.join(names)} [P,#{d:#x}] size {sz}"))
                if m.startswith("ld"):
                    for i in range(n):
                        if d + sz * i in fields:
                            new_t[reg64(names[i])] = "V"
            if m.startswith("st") and base not in ("sp", "x29"):
                for o in regs:
                    k = t.get(reg64(ins.reg_name(o.reg)))
                    if k in ("P", "V"):
                        ev.append((ins.address, "STORE", f"{k} -> [{base},#{d:#x}]"))
        elif m == "mov" and len(ops) == 2 and ops[1].type == ARM64_OP_REG:
            src = reg64(ins.reg_name(ops[1].reg))
            if src in t:
                new_t[reg64(ins.reg_name(ops[0].reg))] = t[src]
        elif m not in ("bl", "blr", "b", "br", "ret", "retab", "adrp"):
            read = ops if m in CMP else ops[1:]
            if any(o.type == ARM64_OP_REG and t.get(reg64(ins.reg_name(o.reg))) == "V" for o in read):
                ev.append((ins.address, "V", f"{m} {ins.op_str}"))
                if m in CARRY or m.startswith(("scvtf", "ucvtf")):
                    new_t[reg64(ins.reg_name(ops[0].reg))] = "V"
        if m in ("bl", "b") and ops[0].type == ARM64_OP_IMM:
            fo = b.func_of(ops[0].imm)
            # a B inside the function or into the middle of another is a jump, not a tail call
            if m == "bl" or (fo and fo[0] == ops[0].imm and fo[0] != f0):
                args = {i: t[a] for i, a in enumerate(ARGS) if a in t}
                if args:
                    calls.append((ins.address, ops[0].imm, args))
        _, written = ins.regs_access()
        restore = bool(mem) and m in ("ldp", "ldr") and reg64(ins.reg_name(mem[0].mem.base)) in ("sp", "x29")
        for r in written:
            rn = reg64(ins.reg_name(r))
            # an epilogue restore of x19-x28: the linear sweep meets it before the blocks laid out after it
            if restore and rn in {f"x{i}" for i in range(19, 29)}:
                continue
            if rn not in new_t:
                t.pop(rn, None)
            if rn not in new_s:
                s.pop(rn, None)
        if m.startswith("bl"):
            for r in CLOBBER:
                t.pop(r, None)
                s.pop(r, None)
        t.update(new_t)
        s.update(new_s)
    return ev, calls, virt


def walk(b: Bin, seeds: list[int], reg: str, fields: set[int], this_slot: int | None, depth: int) -> tuple[dict, list]:
    """Breadth-first over callees from the seeds; returns per function its events and calls, and the unresolved."""
    q: deque = deque()
    for f in seeds:
        init = (("x0", "T"), (reg, "P")) if this_slot is not None else ((reg, "P"),)
        cols = b.seed_cols(f, this_slot) if this_slot is not None else ()
        q.append((f, init, 0, None, cols))
    seen, res, unresolved = set(), {}, []
    while q:
        f, init, d, parent, cols = q.popleft()
        key = (f, init, cols if ("x0", "T") in init else ())
        fo = b.func_of(f)
        if key in seen or not fo or fo[0] != f:
            continue
        seen.add(key)
        ev, calls, virt = analyse(b, fo[0], fo[1], dict(init), fields)
        r = res.setdefault(f, {"depth": d, "parent": parent, "ev": [], "calls": [], "virt": []})
        r["depth"] = min(r["depth"], d)
        r["ev"] += [e for e in ev if e not in r["ev"]]
        r["calls"] += [(a, tg, {f"x{i}": k for i, k in ar.items()}) for a, tg, ar in calls]
        if d >= depth:
            continue
        for _, tg, ar in calls:
            ni = tuple(sorted((f"x{i}", k) for i, k in ar.items() if k in ("P", "V") or (i == 0 and k == "T")))
            if any(k in ("P", "V") for _, k in ni):
                q.append((tg, ni, d + 1, f, cols))
        for a, sf, ar in virt:
            if sf[0] == "fn":
                cl, off = b.singleton((sf[1], sf[2])), sf[3]
            elif sf[0] == "thisfn" and cols:
                cl, off = list(cols), sf[1]
            else:
                cl, off = [], 0
            tgs = b.slot_targets(cl, off)
            r["virt"].append((a, sf[0], off, sorted(tgs)))
            if not tgs or len(tgs) > 12:  # a generic column (dozens of overrides) says nothing about this call
                unresolved.append((f, a, sf[0], len(tgs)))
                continue
            ni = tuple(sorted({(f"x{i}", k) for i, k in ar.items()} | {("x0", "T")}))
            for tg in tgs:
                q.append((tg, ni, d + 1, f, tuple(cl)))
    return res, unresolved


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("seeds", nargs="+", help="main+0xOFF or @FILE")
    ap.add_argument("--reg", default="x1", help="the register holding the pointer at each seed's entry")
    ap.add_argument("--field", action="append", default=[], help="offset whose loaded value is followed (V)")
    ap.add_argument("--this-slot", help="vtable byte offset of the seed in its class (resolves this->vcall)")
    ap.add_argument("--depth", type=int, default=8)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--db", type=Path, default=ROOT / "build/bindb.sqlite")
    ap.add_argument("--exefs", type=Path, default=Path(os.environ.get("MKW_GAME", ROOT / "game")) / "exefs")
    a = ap.parse_args()
    b = Bin(a.db, a.exefs)
    words = []
    for s in a.seeds:
        words += Path(s[1:]).read_text().split() if s.startswith("@") else [s]
    seeds = [b.base + int(w.split("+")[-1], 16) for w in words if w.startswith("main+")]
    fields = {int(f, 0) for f in a.field}
    res, unresolved = walk(b, seeds, a.reg, fields, int(a.this_slot, 0) if a.this_slot else None, a.depth)
    rel = lambda x: f"main+{x - b.base:#x}"  # noqa: E731
    for f, r in sorted(res.items(), key=lambda kv: (kv[1]["depth"], kv[0])):
        if not r["ev"]:
            continue
        print(f"{rel(f)}  depth {r['depth']}" + (f"  from {rel(r['parent'])}" if r["parent"] else ""))
        for addr, kind, text in r["ev"]:
            print(f"    {rel(addr)}  {kind:5} {text}")
    print(
        f"\n{len(res)} functions, depth {max((r['depth'] for r in res.values()), default=0)}, "
        f"{sum(1 for r in res.values() if any(e[1] == 'V' for e in r['ev']))} use a followed value, "
        f"{len(unresolved)} indirect calls unresolved:"
    )
    for f, addr, kind, n in unresolved:
        print(f"    {rel(addr)} in {rel(f)}: {kind}" + (f", {n} candidates" if n else ""))
    if a.json:
        conv = {
            rel(f): {
                **r,
                "parent": r["parent"] and rel(r["parent"]),
                "ev": [(rel(x), k, t) for x, k, t in r["ev"]],
                "calls": [(rel(x), rel(tg), ar) for x, tg, ar in r["calls"]],
                "virt": [(rel(x), k, o, [rel(t) for t in tg]) for x, k, o, tg in r["virt"]],
            }
            for f, r in res.items()
        }
        a.json.write_text(json.dumps(conv, indent=1))


if __name__ == "__main__":
    main()
