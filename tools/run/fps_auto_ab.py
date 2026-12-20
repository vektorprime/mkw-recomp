#!/usr/bin/env python3
"""MKW_FPS=auto's controller (runtime/core/boot/fps_auto.c) from several git refs, fed the same frame series: the
seconds each spends at 20 fps or slower and the interval it ends on.

Why: competing fixes of the controller come as separate PRs (#1249, #1256 and #1260 for #1247 on 14/12/2026); comparing
them took a hand-written harness. This builds fps_auto.c with its struct from host.h at each ref (git show, nothing
checked out) and replays a player's CapFrameX capture (MsBetweenPresents) plus fixed cases: a hitch among 22 ms frames,
two hitches, steady loads of 35-80 ms and 30-40 ms with jitter. The model: the frame's work is the series value, its
real period the longer of it and the interval, the game time it advances the interval.

Usage:
  uv run tools/run/fps_auto_ab.py main pr/1260 [--capfx FILE.json [--flat A:B=MS]] [--series FILE]
  A ref `pr/N` is fetched from origin (pull/N/head). --flat replaces frames A..B of the capture (index) that sit at a
  held interval with MS: the controller's own 50 ms presents are not the machine's work.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "runtime/core/boot/fps_auto.c"
HOST_H = "runtime/core/base/host.h"
HEAD_BEGIN, HEAD_END = "#define FPS_AUTO_MAX 4", "int probe_discord(void);"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fps_auto_h.inc"
#include "fps_auto.inc"
static FpsAuto a;
static double slow_s;
static double tick(void) { return 1000.0 / (a.hz > 0 ? a.hz : 60); }
static void feed(double ms) {
    double game = a.iv * tick(), real = ms > game ? ms : game;
    fps_auto_step(&a, ms, real, game);
    if (a.iv * tick() > 40.0) slow_s += a.iv * tick() / 1000.0;   // 20 fps or slower
}
int main(void) {   // stdin: one work time in ms per frame
    fps_auto_reset(&a);
    double ms;
    while (scanf("%lf", &ms) == 1) feed(ms);
    printf("%.2f %d\n", slow_s, a.iv);
    return 0;
}
"""

HITCH = [57.08, 70.64, 58.43, 33.05]  # #1247's capture: four presents, then 50 ms for 4.9 s


def cases() -> dict[str, list[float]]:
    jitter = [30 + ((i * 7919) % 1000) / 100 for i in range(1800)]  # 30-40 ms, deterministic
    out = {
        "hitch": [22.0] * 300 + HITCH + [22.0] * 300,
        "hitch x2 2.5s": ([22.0] * 150 + HITCH) * 2 + [22.0] * 300,
        "30-40 jitter": jitter,
    }
    for ms in (35, 40, 45, 60, 80):
        out[f"steady {ms}"] = [float(ms)] * 1200
    return out


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


def resolve(ref: str) -> str:
    if ref.startswith("pr/"):
        n = ref[3:]
        git("fetch", "-q", "origin", f"pull/{n}/head")
        return git("rev-parse", "FETCH_HEAD").strip()
    return ref


def build(ref: str, tmp: Path) -> Path:
    rev = resolve(ref)
    host, src = git("show", f"{rev}:{HOST_H}"), git("show", f"{rev}:{SOURCE}")
    d = tmp / ref.replace("/", "_")
    d.mkdir()
    (d / "fps_auto_h.inc").write_text(host[host.index(HEAD_BEGIN) : host.index(HEAD_END)], encoding="utf-8")
    (d / "fps_auto.inc").write_text(src.split('#include "host.h"', 1)[1], encoding="utf-8")
    (d / "main.c").write_text(HARNESS, encoding="utf-8")
    exe = d / "h"
    subprocess.run(["cc", "-std=gnu11", "-O1", "-w", "-I", str(d), "-o", str(exe), str(d / "main.c")], check=True)
    return exe


def replay(exe: Path, series: list[float]) -> tuple[float, int]:
    out = subprocess.run([str(exe)], input="\n".join(map(str, series)), capture_output=True, text=True, check=True)
    slow, iv = out.stdout.split()
    return float(slow), int(iv)


def capfx(path: Path, flat: str | None) -> list[float]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    ms = [float(x) for x in data["Runs"][0]["CaptureData"]["MsBetweenPresents"]]
    if flat:
        span, value = flat.split("=")
        a, b = (int(x) for x in span.split(":"))
        held = ms[a] if a < len(ms) else 0
        ms = [float(value) if a <= i < b and abs(x - held) < 3 else x for i, x in enumerate(ms)]
    return ms


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("refs", nargs="+", help="git refs, or pr/N for a pull request")
    ap.add_argument("--capfx", type=Path, help="a CapFrameX capture (JSON)")
    ap.add_argument("--flat", help="A:B=MS: frames A..B of the capture at a held interval become MS")
    ap.add_argument("--series", type=Path, help="one work time in ms per line")
    args = ap.parse_args()
    series = cases()
    if args.capfx:
        series = {"capture": capfx(args.capfx, args.flat), **series}
    if args.series:
        series = {"series": [float(x) for x in args.series.read_text().split()], **series}
    with tempfile.TemporaryDirectory(dir=ROOT / "scratchpad" if (ROOT / "scratchpad").is_dir() else None) as t:
        exes = {ref: build(ref, Path(t)) for ref in args.refs}
        print("s at <=20 fps (final interval)")
        print("\t".join(["series", *args.refs]))
        for name, s in series.items():
            cells = [f"{slow:.2f} ({iv})" for slow, iv in (replay(exes[r], s) for r in args.refs)]
            print("\t".join([name, *cells]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
