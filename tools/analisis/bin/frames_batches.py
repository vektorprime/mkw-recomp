#!/usr/bin/env python3
"""The open batches of per-step sites (docs/logic-hz/<v>/): check their files, list their state, compare readings.

Why: running the logic at any N steps per second needs every site that counts 1/60 s steps without a time read and
classified, ~2 000 in 1.9.0. That reading is open to contributors with no assignments: a batch is claimed by a pull
request with its reading, and a batch already read gets a second reading that is compared with the first. The CI has
no copy of the game, so it can only check the form of each file (this); the maintainers check each verdict against the
binary with frames_merge.py when they merge it.

Files of docs/logic-hz/<v>/:
  <batch>.in.tsv     the sites to read: site form function value field census
  <batch>.<who>.tsv  one reading (who = a GitHub login, or `maintainers`): site verdict const_site kind value note,
                     one row per input site, and a row more for a site found while reading one of them (the other
                     arm of a timer, the real constant of a smoothing)

Usage:
  uv run tools/analisis/bin/frames_batches.py --check [--version 190]   every reading well formed (tools/docs/check.py)
  uv run tools/analisis/bin/frames_batches.py --compare d07             the sites where two readings of d07 disagree
  The table of docs/logic-hz/<v>/README.md is the cog block of emit().
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
IN_HEADER = ["site", "form", "function", "value", "field", "census"]
OUT_HEADER = ["site", "verdict", "const_site", "kind", "value", "note"]
VERDICTS = {"TICK", "LERP", "DECAY", "SCALE", "SCALE2", "DATA", "KEEP", "OUT", "UNSURE"}
CONSTS = {"LERP", "DECAY", "SCALE", "SCALE2"}
KINDS = ("fmov", "load", "movz", "imm")  # imm: the amount is the instruction's immediate (subs w8, w8, #2)
SITE = re.compile(r"main\+0x[0-9a-f]+$")
READING = re.compile(r"(?P<batch>[a-z0-9]+)\.(?P<who>[A-Za-z0-9-]+)\.tsv$")


def folder(version: str) -> Path:
    return ROOT / "docs/logic-hz" / version


def rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as f:
        r = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(r, [])
        return header, [dict(zip(header, line)) for line in r if line]


def readings(version: str) -> dict[str, dict[str, Path]]:
    """batch -> who -> reading file."""
    got: dict[str, dict[str, Path]] = {}
    for p in sorted(folder(version).glob("*.tsv")):
        m = READING.match(p.name)
        if m and m["who"] != "in":
            got.setdefault(m["batch"], {})[m["who"]] = p
    return got


def check_reading(sites: list[str], path: Path) -> list[str]:
    header, got = rows(path)
    name = path.relative_to(ROOT)
    if header != OUT_HEADER:
        return [f"{name}: header must be {' '.join(OUT_HEADER)} (tab-separated)"]
    errors, seen = [], set()
    for n, row in enumerate(got, 2):
        site, verdict = row.get("site", ""), row.get("verdict", "")
        if not SITE.match(site) or verdict not in VERDICTS:
            errors.append(f"{name}:{n}: site main+0x... and a verdict of {', '.join(sorted(VERDICTS))}")
            continue
        if verdict in CONSTS and not (SITE.match(row.get("const_site", "")) and row.get("kind") in KINDS):
            errors.append(f"{name}:{n}: a {verdict} gives const_site main+0x... and kind {'|'.join(KINDS)}")
        seen.add(site)
    errors += [f"{name}: no row for {s}" for s in sites if s not in seen]
    return errors


def check(version: str) -> list[str]:
    errors = []
    for batch, who in readings(version).items():
        inp = folder(version) / f"{batch}.in.tsv"
        if not inp.exists():
            errors.append(f"{inp.relative_to(ROOT)}: missing for its readings")
            continue
        sites = [r["site"] for r in rows(inp)[1]]
        for path in who.values():
            errors += check_reading(sites, path)
    return errors


def compare(version: str, batch: str) -> list[str]:
    """One line per site where two readings differ in verdict or constant."""
    got = {who: {r["site"]: r for r in rows(p)[1]} for who, p in readings(version).get(batch, {}).items()}
    names, out = sorted(got), []
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            for site in sorted(set(got[a]) | set(got[b])):
                ra, rb = got[a].get(site, {}), got[b].get(site, {})
                key = ("verdict", "const_site", "value")
                if tuple(ra.get(k) for k in key) != tuple(rb.get(k) for k in key):
                    out.append(f"{site}\t{a}: {ra.get('verdict', '-')} {ra.get('note', '')}\n"
                               f"\t{b}: {rb.get('verdict', '-')} {rb.get('note', '')}")  # fmt: skip
    return out


def runs(census: list[str]) -> str:
    every = sum(c.startswith(("step", "xN")) for c in census)
    return "every step" if every == len(census) else "not every step" if every == 0 else "mixed"


def emit(cog, version: str = "190") -> None:  # noqa: ANN001  (cogapp's module object)
    """The state of each batch, for the README of its folder."""
    done, lines, open_sites = readings(version), [], 0
    for inp in sorted(folder(version).glob("*.in.tsv"), key=natural):
        batch = inp.name.removesuffix(".in.tsv")
        got = rows(inp)[1]
        forms = "/".join(sorted({r["form"] for r in got}))
        who = ", ".join(f"[{w}]({p.name})" for w, p in sorted(done.get(batch, {}).items()))
        open_sites += 0 if who else len(got)
        lines.append(
            f"| [{batch}]({inp.name}) | {forms} | {runs([r['census'] for r in got])} | {len(got)} | {who or '**open**'} |"
        )
    cog.outl(f"{len(lines) - sum(1 for ln in lines if ln.endswith('**open** |'))} of {len(lines)} batches read, "
             f"{open_sites} sites open.\n")  # fmt: skip
    cog.outl("| Batch | Form | Its functions run | Sites | Read by |")
    cog.outl("|---|---|---|---|---|")
    for ln in lines:
        cog.outl(ln)


def natural(p: Path) -> tuple:
    """d2 before d10, e2a after e1."""
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--version", default="190")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--compare", metavar="BATCH")
    a = ap.parse_args()
    if a.compare:
        print("\n".join(compare(a.version, a.compare)) or "no disagreement")
        return 0
    errors = check(a.version)
    for e in errors:
        print(f"docs: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
