"""MKW_GPU_CLOCKS=adaptive's rule (runtime/gfx/vk/device/vk_pstate_adapt.h, header only), driven tick by tick:

- the standard pstate stays while the render thread waits for the GPU 10 % of the time or less;
- two looks in a row above 10 % ask for the peak, one alone does not; a tick's share counts up to 15 %, so one tick
  of 100 % among idle ones is not a look above 10 %;
- the peak is held 30 s, then the standard is tried; a try that comes back within 6 s doubles the hold (60 s, then up
  to 240 s), and one that holds puts the next hold back to 30 s;
- the half second after a change is not looked at.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_pstate_adapt.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_pstate_adapt.h"

DRIVER = r"""
#include <stdio.h>
#include <stdlib.h>
#include "adapt.inc"
// stdin: one share per line (0..1), one tick each, half a second apart; prints the state after each tick
int main(void) {
    PstateAdapt a;
    int64_t now = 0;
    pstate_adapt_init(&a, now);
    double s;
    while (scanf("%lf", &s) == 1) {
        now += ADAPT_TICK_NS;
        printf("%d\n", pstate_adapt_tick(&a, now, s));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"adapt.inc": SOURCE.read_text(encoding="utf-8")}
    return srccut.build(tmp_path_factory.mktemp("adapt"), DRIVER, cuts, flags=("-std=gnu11", "-O1", "-Wall", "-Werror"))


def run(exe: Path, shares: list[float]) -> list[int]:
    r = subprocess.run([str(exe)], input="\n".join(map(str, shares)) + "\n", capture_output=True, text=True, check=True)
    return [int(x) for x in r.stdout.split()]


STD, PEAK = 1, 4
TICKS_S = 2  # ticks per second


def first(states: list[int], state: int, start: int = 0) -> int:
    return next(i for i in range(start, len(states)) if states[i] == state)


def test_low_wait_stays_standard(exe: Path) -> None:
    assert set(run(exe, [0.10] * 200)) == {STD}


def test_two_looks_above_ask_for_peak(exe: Path) -> None:
    s = run(exe, [0.2] * 20)
    # the first tick comes as the settling ends: looks of ticks 0-3 and 4-7, the peak at the eighth tick
    assert first(s, PEAK) == 7
    one = run(exe, [0.0] + [0.2] * 4 + [0.0] * 40)
    assert set(one) == {STD}


def test_tick_share_is_capped(exe: Path) -> None:
    # each look: one tick at 100 % and three at 0 % -> 0.15 / 4 = 3.75 %: never the peak
    assert set(run(exe, [0.0] + [1.0, 0.0, 0.0, 0.0] * 30)) == {STD}


def test_hold_and_try(exe: Path) -> None:
    s = run(exe, [0.5] * (400 * TICKS_S))
    p1 = first(s, PEAK)
    t1 = first(s, STD, p1)
    assert (t1 - p1) == 30 * TICKS_S
    p2 = first(s, PEAK, t1)
    assert p2 - t1 <= 6 * TICKS_S  # came straight back
    t2 = first(s, STD, p2)
    assert t2 - p2 == 60 * TICKS_S  # the hold doubled
    p3 = first(s, PEAK, t2)
    t3 = first(s, STD, p3)
    assert t3 - p3 == 120 * TICKS_S


def test_try_that_holds_resets_hold(exe: Path) -> None:
    busy = run(exe, [0.5] * (200 * TICKS_S))
    t2 = first(busy, STD, first(busy, PEAK, first(busy, STD, first(busy, PEAK))))  # the second try, after a 60 s hold
    idle = 20 * TICKS_S
    s = run(exe, [0.5] * (t2 + 1) + [0.0] * idle + [0.5] * (80 * TICKS_S))
    assert set(s[t2 : t2 + idle]) == {STD}  # the try holds while the GPU is not waited for
    p = first(s, PEAK, t2 + idle)
    assert first(s, STD, p) - p == 30 * TICKS_S  # and the next hold is the shortest again
