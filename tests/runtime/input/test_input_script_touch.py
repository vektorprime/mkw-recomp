"""A script's TOUCH line (runtime/input/input_script.c script_parse and script_touch), cut from the real source: "<frame>
TOUCH <x> <y> [hold] [x2 y2]" puts one finger down on the 1920x1080 panel at its frame, keeps it for the hold and lifts
it once after; with x2 y2 the finger slides from x, y to x2, y2 over the hold; a point off the panel, without y or with
x2 alone is refused. Why: the screens that answer a touch are found by a run whose script or MKW_CTL taps them, as
mkw-neo's DM_KEYS T step does, and a photo mode sticker is placed by dragging it.

Usage: uv run pytest tests/runtime/input/test_input_script_touch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input_script.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { void *p; } PlatMutex;
#define PLAT_MUTEX_INIT {0}
static void rt_log(const char *fmt, ...) { (void)fmt; }

#include "input.h"
#include "input_map.h"
#include "input_touch.h"

static int downs, ups;
static float lx, ly;
void input_touch_event(uint64_t finger, int down, float px, float py) {
    (void)finger;
    if (down) downs++, lx = px, ly = py;
    else ups++;
}

#include "pieces.inc"

int main(void) {
    char line[64];
    ScriptEv e;
    snprintf(line, sizeof line, "100 TOUCH 640 360 10");
    assert(script_parse(line, 1, &e) == 1 && e.stick == SCRIPT_TOUCH && e.x == 640 && e.y == 360);
    assert(e.at == 100 && e.hold == 10);
    for (uint64_t t = 90; t < 130; t++) script_touch(&e, 0, t, t);
    assert(downs == 1 && ups == 1 && lx == 640 && ly == 360);
    snprintf(line, sizeof line, "5 TOUCH 1920 10");
    assert(script_parse(line, 2, &e) == -1);
    snprintf(line, sizeof line, "5 TOUCH 10");
    assert(script_parse(line, 3, &e) == -1);
    snprintf(line, sizeof line, "5 TOUCH 0 1079");
    assert(script_parse(line, 4, &e) == 1 && e.hold == 4);
    // a drag: down at the start point, moved each tick, at the end point on the hold's last tick, then lifted
    downs = ups = 0;
    snprintf(line, sizeof line, "200 TOUCH 100 100 11 1100 600");
    assert(script_parse(line, 5, &e) == 1 && e.x2 == 1100 && e.y2 == 600 && e.hold == 11);
    script_touch(&e, 0, 200, 200);
    assert(downs == 1 && lx == 100 && ly == 100);
    script_touch(&e, 0, 205, 205);
    assert(downs == 2 && lx == 600 && ly == 350);
    for (uint64_t t = 206; t < 220; t++) script_touch(&e, 0, t, t);
    assert(downs == 7 && ups == 1 && lx == 1100 && ly == 600);
    snprintf(line, sizeof line, "5 TOUCH 10 10 6 20");
    assert(script_parse(line, 6, &e) == -1);
    snprintf(line, sizeof line, "5 TOUCH 10 10 6 1920 20");
    assert(script_parse(line, 7, &e) == -1);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pieces = srccut.between(SOURCE, "#define PULSE_TICKS", "static ScriptEv *script_ev;")
    pieces += "".join(srccut.function(SOURCE, h) for h in ("static int script_parse(", "static void script_touch("))
    cuts = {"pieces.inc": pieces}
    for h in ("input.h", "input_map.h", "input_touch.h"):
        cuts[h] = (ROOT / "runtime/input" / h).read_text(encoding="utf-8")
    return srccut.build(tmp_path_factory.mktemp("input_script_touch"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip


def test_a_touch_line_taps_the_panel_for_its_hold(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
