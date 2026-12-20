#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""One row of fixed fields from a player's mkw.log: version, machine, settings, race speed, frame times and first error.

Why: performance reports came in as free text and were copied by hand into a Markdown table (20 rows by 09/12/2026),
while RecompLauncher's reviews alone bring hundreds of logs. Every log turns into the same row here, so the issues'
table (docs/project/performance/), the reviews' census and the bot read one thing; no one copies a figure by hand.

The race speed is the mean of game.c's 5 s `game: speed` windows between the log's `race: in a race` and `race: out of
the race` lines (game seconds per real second: 1.00x is the console's pace), and the session speed that of all of
them (logs older than the `race:` lines only have that one); the frame times are the log's
`frametime: exit` line, written when the game closes normally.

Usage: uv run tools/github/logrow.py LOG...            (one TSV row per log, with a header)
       uv run tools/github/logrow.py --json LOG...     (one JSON object per line)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sigcheck import ERROR  # noqa: E402

FIELDS = (
    "version", "os", "gpu", "vram_mib", "lines", "lines_3d", "temporal", "framegen", "views",
    "race_s", "race_speed", "menu_speed", "session_speed", "fps_mean", "fps_low1", "over_25ms", "over_50ms", "exit_s", "error",
)  # fmt: skip

VERSION = re.compile(r"\[host\] log: (.*?) \(MKW Recomp ([\w.+-]+)\)")
GPU = re.compile(r"\[host\] vk: using gpu \d+: (.+)")
VRAM = re.compile(r"heap 1 limited to \d+ MiB: budget (\d+) MiB")
RES = re.compile(r"\[host\] resolution: (\d+) lines \(3D (\d+)")
TEMPORAL = re.compile(r"\[host\] temporal: (DLSS|FSR [\d.]+) \(MKW_TEMPORAL")
FRAMEGEN = re.compile(r"\[host\] vk: frame generation \dx: game frame")
VIEWS = re.compile(r"\[host\] race: (?:split screen with (\d) player views|one player view)")
IN_RACE = re.compile(r"\[host\] race: (in a race|out of the race) at")
SPEED = re.compile(r"game: speed ([\d.]+)x over ([\d.]+) s")
EXIT = re.compile(
    r"frametime: exit: \d+ frames in ([\d.]+) s, mean ([\d.]+) fps, 1% low ([\d.]+) fps, over 25 ms (\d+), 50 ms (\d+)"
)


def os_of(log_path: str) -> str:
    """The player's OS from where the log says it lives: a drive letter is Windows, /home/deck a Steam Deck."""
    if re.match(r"^[A-Za-z]:\\", log_path):
        return "windows"
    if log_path.startswith("/home/deck/"):
        return "steamdeck"
    return "linux" if log_path.startswith("/") else ""


def mean_speed(xs: list[tuple[float, float]]) -> tuple[float, float]:
    """Seconds covered and the time-weighted mean speed of (speed, seconds) windows; (0, 0) when there are none."""
    secs = sum(s for _, s in xs)
    return (secs, sum(v * s for v, s in xs) / secs) if secs else (0.0, 0.0)


def row(text: str) -> dict[str, str]:
    r = dict.fromkeys(FIELDS, "")
    racing = False
    race: list[tuple[float, float]] = []
    menu: list[tuple[float, float]] = []
    for line in text.splitlines():
        if m := SPEED.search(line):
            (race if racing else menu).append((float(m[1]), float(m[2])))
        elif m := IN_RACE.search(line):
            racing = m[1] == "in a race"
        elif m := VIEWS.search(line):
            r["views"] = m[1] or "1"
        elif (m := VERSION.search(line)) and not r["version"]:
            r["os"], r["version"] = os_of(m[1]), m[2]
        elif (m := GPU.search(line)) and not r["gpu"]:
            r["gpu"] = m[1].strip()
        elif (m := VRAM.search(line)) and not r["vram_mib"]:
            r["vram_mib"] = m[1]
        elif (m := RES.search(line)) and not r["lines"]:
            r["lines"], r["lines_3d"] = m[1], m[2]
        elif (m := TEMPORAL.search(line)) and not r["temporal"]:
            r["temporal"] = m[1].lower().replace(" ", "")
        elif FRAMEGEN.search(line):
            r["framegen"] = "on"
        elif m := EXIT.search(line):
            r["exit_s"], r["fps_mean"], r["fps_low1"], r["over_25ms"], r["over_50ms"] = m.groups()
        elif not r["error"] and ERROR.search(line):
            r["error"] = line.split("] ", 1)[-1].strip()[:160]
    secs, speed = mean_speed(race)
    if secs:
        r["race_s"], r["race_speed"] = f"{secs:.0f}", f"{speed:.2f}"
    secs, speed = mean_speed(menu)
    if secs:
        r["menu_speed"] = f"{speed:.2f}"
    # all windows: the only speed of the logs before the `race:` lines (108 of RecompLauncher's 635, 09/12/2026)
    secs, speed = mean_speed(race + menu)
    if secs:
        r["session_speed"] = f"{speed:.2f}"
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("logs", nargs="+", type=Path)
    a = ap.parse_args()
    if not a.json:
        print("log\t" + "\t".join(FIELDS))
    for p in a.logs:
        r = row(p.read_text(errors="replace"))
        print(json.dumps({"log": str(p), **r}) if a.json else f"{p}\t" + "\t".join(r[f] for f in FIELDS))


if __name__ == "__main__":
    main()
