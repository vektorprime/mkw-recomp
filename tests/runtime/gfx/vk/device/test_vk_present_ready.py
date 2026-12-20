"""MKW_PRESENT_READY's rule (runtime/gfx/vk/device/vk_present_ready.h, header only), present by present:

- a frame the GPU finished before its slot goes out at its slot;
- a frame finished after its slot goes out when the GPU finished it;
- the frame after a late one is held to the late one's present plus 15/16 of the slot interval, so no shown interval
  is shorter than that, and the presents come back to the slot grid within a few frames;
- an interval over 100 ms (a load) holds nothing.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_present_ready.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_present_ready.h"

DRIVER = r"""
#include <stdio.h>
#include "ready.inc"
// stdin: "slot done" per line, in microseconds; prints the time each present goes out at, in microseconds
int main(void) {
    unsigned long long at, done, last = 0, last_at = 0;
    while (scanf("%llu %llu", &at, &done) == 2) {
        unsigned long long t = present_ready_at(at * 1000, done * 1000, last, last_at ? at * 1000 - last_at : 0);
        printf("%llu\n", t / 1000);
        last = t, last_at = at * 1000;
    }
    return 0;
}
"""

PERIOD = 16_667  # us, 60 fps


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"ready.inc": SOURCE.read_text(encoding="utf-8")}
    return srccut.build(tmp_path_factory.mktemp("ready"), DRIVER, cuts, flags=("-std=gnu11", "-O1", "-Wall", "-Werror"))


def run(exe: Path, frames: list[tuple[int, int]]) -> list[int]:
    text = "".join(f"{a} {d}\n" for a, d in frames)
    r = subprocess.run([str(exe)], input=text, capture_output=True, text=True, check=True)
    return [int(x) for x in r.stdout.split()]


def grid(n: int, start: int = 1_000_000) -> list[int]:
    return [start + i * PERIOD for i in range(n)]


def test_ready_frames_go_at_their_slot(exe: Path) -> None:
    slots = grid(10)
    assert run(exe, [(s, s - 3000) for s in slots]) == slots


def test_late_frame_goes_when_done(exe: Path) -> None:
    slots = grid(3)
    out = run(exe, [(slots[0], slots[0] - 1000), (slots[1], slots[1] + 4000), (slots[2], slots[2] - 1000)])
    assert out[1] == slots[1] + 4000


def test_frame_after_late_one_is_spaced_and_catches_up(exe: Path) -> None:
    slots = grid(12)
    done = [s - 1000 for s in slots]
    done[2] = slots[2] + 4000  # one frame 4 ms late, the rest early
    out = run(exe, list(zip(slots, done, strict=True)))
    shown = [b - a for a, b in zip(out, out[1:], strict=False)]
    # no shown interval shorter than 15/16 of the period (without the rule: 12.7 ms after the late frame)
    assert min(shown) >= PERIOD - PERIOD // 16 - 1  # (-1: whole microseconds)
    # back on the slot grid within four frames (1/16 of the period, ~1 ms, a frame)
    assert out[2 + 4 :] == slots[2 + 4 :]
    assert out[3] > slots[3]


def test_long_interval_holds_nothing(exe: Path) -> None:
    out = run(exe, [(1_000_000, 999_000), (1_000_000 + 200_000, 1_000_000 + 150_000)])
    assert out == [1_000_000, 1_200_000]
