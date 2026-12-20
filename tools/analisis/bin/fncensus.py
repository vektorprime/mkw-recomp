#!/usr/bin/env python3
"""How often each listed function ran in a MKW_FN_CENSUS run: every step, several times a step, now and then, or never.

Why: fps-libres reads by hand only what counts the logic's steps, and the static call graph reaches all of main through
vtable slots, so a census run (runtime/core/diag/fncensus.c) says what ran. Its .out file has, per function, calls,
frames_hit, first_frame, last_frame and run_frames; this turns them into one class per function, the same in every
script. A function called once has frames_hit == span == 1, so "half of the frames since its first call" alone made
start-up code look per step (10/12/2026: 3 870 of 5 579 counters, in functions of under 10 frames): a class needs
at least --min-frames frames.

Classes: never (no call), step (in >= half of the frames since its first call, 0.5-2 calls per frame hit, and at least
--min-frames frames), xN (the same with more calls per frame: once per kart or object), sometimes (the rest that ran).

Usage: uv run tools/analisis/bin/fncensus.py FNCENSUS.list.out [--min-frames 60] [--tsv OUT]
  Prints the count per class; --tsv writes function, class, calls, frames_hit.
"""

from __future__ import annotations

import argparse
import collections
from pathlib import Path

MIN_FRAMES = 60


def classify(path: Path, min_frames: int = MIN_FRAMES) -> dict[str, tuple[str, int, int]]:
    """{function: (class, calls, frames_hit)} of a census .out file."""
    out = {}
    for line in path.read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        fn, calls, hit, first, last = line.split("\t")[:5]
        calls, hit, first, last = int(calls), int(hit), int(first), int(last)
        span = max(last - first + 1, 1)
        if not calls:
            kind = "never"
        elif hit >= min_frames and hit / span >= 0.5:
            kind = "step" if 0.5 <= calls / hit <= 2 else "xN"
        else:
            kind = "sometimes"
        out[fn] = (kind, calls, hit)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("census", type=Path)
    ap.add_argument("--min-frames", type=int, default=MIN_FRAMES)
    ap.add_argument("--tsv", type=Path)
    a = ap.parse_args()
    cls = classify(a.census, a.min_frames)
    for kind, n in sorted(collections.Counter(k for k, _, _ in cls.values()).items()):
        print(f"{kind}\t{n}")
    if a.tsv:
        a.tsv.write_text("function\tclass\tcalls\tframes_hit\n" +
                         "".join(f"{fn}\t{k}\t{c}\t{h}\n" for fn, (k, c, h) in cls.items()))


if __name__ == "__main__":
    main()
