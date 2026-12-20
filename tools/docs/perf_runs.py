#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""The performance runs of docs/project/performance.tsv: add a report's row from its log, check the file, and write the
summary tables of docs/project/performance.md (a cog block).

Why: until 09/12/2026 every report was copied by hand into a Markdown table of free text ("~48 fps (~21 ms)"), 20 rows
that could not be filtered or compared, and reports closed as duplicates never reached it (#1143 #1185). Now a row has
fixed fields, made from the player's mkw.log by tools/github/logrow.py; GitHub shows the TSV as a table with a search
box, and the page only carries summaries generated from it.

Usage: uv run tools/docs/perf_runs.py add N [--log FILE] [--note TEXT]   (row of issue N from scratchpad/issues/N/)
       uv run tools/docs/perf_runs.py --check                            (exit 1 if a row is malformed or out of order)
       uv run cog -r -I tools/docs docs/project/performance.md          (rewrites the summaries)
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "docs/project/performance.tsv"
ISSUES = ROOT / "scratchpad/issues"
sys.path.insert(0, str(ROOT / "tools/github"))
import logrow  # noqa: E402
from classify import form_field  # noqa: E402

LOG_FIELDS = ("version", "os", "gpu", "vram_mib", "lines", "lines_3d", "temporal", "framegen", "views", "race_s",
              "race_speed", "fps_mean", "fps_low1", "over_25ms", "exit_s")  # fmt: skip
COLUMNS = (*LOG_FIELDS[:4], "cpu", *LOG_FIELDS[4:], "scene", "source", "note")
NUMERIC = (
    "vram_mib",
    "lines",
    "lines_3d",
    "views",
    "race_s",
    "race_speed",
    "fps_mean",
    "fps_low1",
    "over_25ms",
    "exit_s",
)
SOURCE = re.compile(r"^(#\d+|maintainer)$")


def load(path: Path | None = None) -> list[dict[str, str]]:
    path = path or DATA  # read at call time: a test points DATA at its own file
    return list(csv.DictReader(path.read_text(encoding="utf-8").splitlines(), delimiter="\t"))


def dump(rows: list[dict[str, str]], path: Path | None = None) -> None:
    path = path or DATA
    out = io.StringIO()
    w = csv.DictWriter(out, COLUMNS, delimiter="\t", lineterminator="\n")
    w.writeheader()
    w.writerows(sorted(rows, key=key))
    path.write_text(out.getvalue(), encoding="utf-8")


def key(r: dict[str, str]) -> tuple:
    """Version (pre-release, the numbered ones, then `source <commit>`), then internal resolution, lowest first."""
    v = r["version"].lower()
    if v == "pre-release":
        ver: tuple = (0,)
    elif v.startswith("source"):
        ver = (2,)
    else:
        ver = (1, *(int(n) for n in re.findall(r"\d+", v)))
    return ver, int(r["lines"]) if r["lines"].isdigit() else 1 << 30


def errors(rows: list[dict[str, str]]) -> list[str]:
    out = []
    for i, r in enumerate(rows, 2):
        if None in r or any(v is None for v in r.values()):
            out.append(f"line {i}: not {len(COLUMNS)} columns")
            continue
        if not SOURCE.match(r["source"]):
            out.append(f"line {i}: source {r['source']!r} is not #N or maintainer")
        bad = [c for c in NUMERIC if r[c] and not re.fullmatch(r"\d+(\.\d+)?", r[c])]
        if bad:
            out.append(f"line {i}: not a number in {', '.join(bad)}")
    if [key(r) for r in rows] != sorted(key(r) for r in rows):
        out.append("rows out of order: uv run tools/docs/perf_runs.py add rewrites the file sorted")
    return out


def best_logs(n: int, logs: list[Path], form_version: str) -> list[dict[str, str]]:
    """Per version and GPU, the row of the game log with the longest race (then the longest exit line): a report
    attaches setup and launcher logs too, and a thread that follows a slowdown brings one log per release and other
    players' logs (#868: 0.1.18 to 0.1.23 on an RTX 5070, and one RTX 3060 Laptop)."""
    logs = logs or [p for p in sorted((ISSUES / str(n)).glob("*.log")) if not re.search(r"setup|warm|launcher", p.name)]
    best: dict[tuple[str, str], dict[str, str]] = {}
    for p in logs:
        r = logrow.row(p.read_text(errors="replace"))
        r["version"] = r["version"] or form_version
        if not (r["race_s"] or r["fps_mean"]):
            continue
        rank = (float(r["race_s"] or 0), float(r["exit_s"] or 0))
        k = (r["version"], r["gpu"])
        old = best.get(k)
        if old is None or rank > (float(old["race_s"] or 0), float(old["exit_s"] or 0)):
            best[k] = r
    if not best:
        sys.exit(f"#{n}: no game log with a race or an exit line (dev/tools/issues.py {n}, or --log FILE)")
    return list(best.values())


def add(n: int, logs: list[Path], note: str) -> list[dict[str, str]]:
    issue = ISSUES / str(n) / "issue.md"
    body = issue.read_text(encoding="utf-8") if issue.exists() else ""
    form_version = ((form_field(body, "Version") or "").splitlines() or [""])[0]
    form_version = re.sub(r"\s*\(.*", "", form_version).removeprefix("v").strip()
    cpu = ((form_field(body, "CPU and RAM") or "").splitlines() or [""])[0][:60]
    form_gpu = set(re.findall(r"\d{3,}", form_field(body, "GPU and driver") or ""))
    out = []
    for r in best_logs(n, logs, form_version):
        row = {c: r.get(c, "") for c in COLUMNS}
        # the form's CPU is the author's: not for another player's log in the thread (#868's RTX 3060 Laptop)
        mine = not form_gpu or bool(form_gpu & set(re.findall(r"\d{3,}", r["gpu"])))
        row["cpu"], row["scene"] = cpu if mine else "", "race" if r["race_s"] else ""
        row["source"], row["note"] = f"#{n}", note
        out.append(row)
    # A row replaces only the issue's row of its version and GPU, and keeps that row's note when none is given:
    # `add 600 --log F` for one new comment wiped the thread's other players' rows and charlye30's note (18/12/2026).
    same = {(r["version"], r["gpu"]) for r in out}
    old = {(x["version"], x["gpu"]): x for x in load() if x["source"] == f"#{n}"}
    for row in out:
        row["note"] = row["note"] or old.get((row["version"], row["gpu"]), {}).get("note", "")
    keep = [x for x in load() if x["source"] != f"#{n}" or (logs and (x["version"], x["gpu"]) not in same)]
    dump(keep + out)
    return out


def short_gpu(name: str) -> str:
    """One name per model, whatever the driver calls it: `AMD Radeon RX 9070 XT (RADV GFX1201)` and `RX 9070 XT` are
    the same card, `AMD Custom GPU 0932 (RADV VANGOGH)` is a Steam Deck."""
    if re.search(r"Custom GPU 0(405|932)|VANGOGH", name):
        return "Steam Deck"
    n = re.sub(r"\s*\(.*?\)", "", name)
    n = re.sub(r"^(NVIDIA |AMD |Intel\(R\) )?(GeForce )?(Radeon (?=RX ))?", "", n)
    n = re.sub(r"\s+\d+ ?GB\b", "", n).replace("Laptop GPU", "Laptop")
    return n.strip() or "?"


def fnum(rows: list[dict[str, str]], col: str) -> float | None:
    xs = [float(r[col]) for r in rows if r[col]]
    return statistics.median(xs) if xs else None


def cell(x: float | None, fmt: str) -> str:
    return "" if x is None else format(x, fmt)


def emit(cog) -> None:
    """Per GPU: runs, versions, the median race speed and fps (the cog block of performance.md)."""
    rows = load()
    by_gpu: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        by_gpu.setdefault(short_gpu(r["gpu"]), []).append(r)
    cog.outl(
        "| GPU | Runs | Versions | Race speed (median) | FPS mean (median) | 1% low (median) | Internal resolution |"
    )
    cog.outl("|---|---|---|---|---|---|---|")
    for gpu, rs in sorted(by_gpu.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        # the name breaks a tie of keys ("0.1.26" and "0.1.26-dirty"): set order changes with each run's hash seed
        vers = sorted({r["version"] for r in rs}, key=lambda v: (key({"version": v, "lines": ""}), v))
        lines = sorted({int(r["lines"]) for r in rs if r["lines"].isdigit()})
        speed = fnum(rs, "race_speed")
        cog.outl(
            f"| {gpu} | {len(rs)} | {vers[0] if len(vers) == 1 else vers[0] + ' to ' + vers[-1]} | "
            f"{cell(speed, '.2f') + 'x' if speed else ''} | {cell(fnum(rs, 'fps_mean'), '.0f')} | "
            f"{cell(fnum(rs, 'fps_low1'), '.0f')} | {', '.join(f'{x}p' for x in lines)} |"
        )


RL = ROOT / "docs/project/performance-recomplauncher.tsv"


def emit_rl(cog, group: str) -> None:
    """RecompLauncher's aggregates of one group (version or gpu), written by the maintainers' review tool."""
    rows = [r for r in load(RL) if r["group"] == group]
    first = "Version" if group == "version" else "GPU"
    cog.outl(
        f"| {first} | Reviews | With problems | Game logs | Speed (median) | Logs below 0.98x | FPS mean (median) | 1% low (median) |"
    )
    cog.outl("|---|---|---|---|---|---|---|---|")
    if group == "gpu":
        rows.sort(key=lambda r: -int(r["reviews"]))
    for r in rows:
        speed = f"{r['race_speed']}x" if r["race_speed"] else ""
        slow = f"{r['slow_pct']} %" if r["slow_pct"] else ""
        cog.outl(
            f"| {r['name']} | {r['reviews']} | {r['problems_pct']} % | {r['runs']} | {speed} | {slow} | {r['fps_mean']} | {r['fps_low1']} |"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    a_add = sub.add_parser("add")
    a_add.add_argument("issue", type=lambda s: int(s.lstrip("#")))
    a_add.add_argument("--log", type=Path, action="append", default=[], help="these logs instead of the issue's")
    a_add.add_argument("--note", default="")
    a = ap.parse_args()
    if a.check:
        errs = errors(load())
        for e in errs:
            print(f"docs: docs/project/performance.tsv: {e}", file=sys.stderr)
        sys.exit(1 if errs else 0)
    if a.cmd == "add":
        for r in add(a.issue, a.log, a.note):
            print("\t".join(f"{c}={r[c]}" for c in COLUMNS if r[c]))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
