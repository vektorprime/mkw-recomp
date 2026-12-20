"""The touch screen as the game reads it (runtime/input/input_touch.c), cut from the real source: a finger reaches
TouchScreenState<16> with Start on its first report and End once lifted, a press and lift between two reads still
shows (Start, then End), two fingers keep their own ids, every read is a new sample, a point maps from the window to
the 1920x1080 panel (the stickers' pixels) through the picture's rectangle (a point on the bars is no touch) and lifting every finger (the
menu opening) still reports each End. Why: MKW reads only the newest state once a frame, so without the latch a quick
tap would be lost, and a read with no new sampling number counts as no finger.

Usage: uv run pytest tests/runtime/input/test_input_touch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input_touch.c"
HEADER = ROOT / "runtime/input/input_touch.h"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { void *p; } PlatMutex;
#define PLAT_MUTEX_INIT {0}
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static int logs;
static void rt_log(const char *fmt, ...) { (void)fmt; logs++; }

#include "input_touch.h"
#include "pieces.inc"

static uint8_t st[TOUCH_STATE_SIZE];
static uint64_t now = 1000;

static int32_t i32(int off) { int32_t v; memcpy(&v, st + off, 4); return v; }
static int64_t samp_no(void) { int64_t v; memcpy(&v, st, 8); return v; }
static int count(void) { return i32(8); }
static uint32_t attr(int k) { return (uint32_t)i32(0x10 + 0x28 * k + 0x08); }
static int32_t id(int k) { return i32(0x10 + 0x28 * k + 0x0c); }
static int32_t x(int k) { return i32(0x10 + 0x28 * k + 0x10); }
static int32_t y(int k) { return i32(0x10 + 0x28 * k + 0x14); }
static void read_(void) { now += 16000000; input_touch_fill(st, now); }

int main(void) {
    read_();
    int64_t s0 = samp_no();
    assert(count() == 0);
    read_();
    assert(samp_no() == s0 + 1 && count() == 0);   // a new sample every read

    // a held finger: Start once, then plain reports, End after the lift, then nothing
    input_touch_event(77, 1, 100, 200);
    read_();
    assert(count() == 1 && attr(0) == 1 && id(0) == 0 && x(0) == 100 && y(0) == 200);
    input_touch_event(77, 1, 110, 210);
    read_();
    assert(count() == 1 && attr(0) == 0 && x(0) == 110 && y(0) == 210);
    input_touch_event(77, 0, 0, 0);
    read_();
    assert(count() == 1 && attr(0) == 2);
    read_();
    assert(count() == 0);

    // down and up between two reads: Start in the next read, End in the one after
    input_touch_event(5, 1, 640, 360);
    input_touch_event(5, 0, 0, 0);
    read_();
    assert(count() == 1 && attr(0) == 1 && x(0) == 640);
    read_();
    assert(count() == 1 && attr(0) == 2);
    read_();
    assert(count() == 0);

    // two fingers, their own ids; points past the panel clamp to its last pixel
    input_touch_event(1, 1, 1930, -5);
    input_touch_event(2, 1, 10, 20);
    read_();
    assert(count() == 2 && id(0) == 0 && id(1) == 1 && x(0) == 1919 && y(0) == 0 && x(1) == 10);
    // a finger lifted and a new one down before the End went out: the End and the new Start in the same read
    input_touch_event(1, 0, 0, 0);
    input_touch_event(3, 1, 50, 60);
    read_();
    assert(count() == 3 && attr(0) == 2 && attr(1) == 0 && attr(2) == 1 && id(2) == 2 && x(2) == 50);

    // every finger lifted at once (the menu opened): each still reports its End
    input_touch_lift_all();
    read_();
    assert(count() == 2 && attr(0) == 2 && attr(1) == 2);
    read_();
    assert(count() == 0);
    input_touch_event(2, 0, 0, 0);   // its real lift after: nothing left to end
    read_();
    assert(count() == 0);

    assert(logs == 1);   // the first touch the game read, once

    // the window to the panel through a letterboxed picture (bars of 5 % above and below)
    float pic[4] = {0, 0.05f, 1, 0.9f}, px = -1, py = -1;
    assert(input_touch_panel(0.5f, 0.5f, pic, &px, &py) && px == 960 && py == 540);
    assert(input_touch_panel(0, 0.05f, pic, &px, &py) && px == 0 && py == 0);
    assert(!input_touch_panel(0.5f, 0.02f, pic, &px, &py));   // on the bar
    assert(!input_touch_panel(0.5f, 0.96f, pic, &px, &py));
    float none[4] = {0, 0, 0, 0};
    assert(!input_touch_panel(0.5f, 0.5f, none, &px, &py));
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pieces = srccut.between(SOURCE, "enum { F_EMPTY", "int input_touch_panel(")
    pieces += "".join(srccut.function(SOURCE, h) for h in (
        "int input_touch_panel(", "static int32_t clamp_px(", "void input_touch_fill("))
    cuts = {"pieces.inc": pieces, "input_touch.h": HEADER.read_text(encoding="utf-8")}
    return srccut.build(tmp_path_factory.mktemp("input_touch"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip


def test_touches_reach_the_game_with_start_and_end(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
