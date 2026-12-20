"""The screen kept on only while someone plays (runtime/input/input_sdl.c wakes_screen and input_sdl_screen_keep), cut
from the real source against a scripted SDL: a key, the mouse, a touch, a button or a stick past a third of its travel
count as input; a stick's drift and a generic joystick's axes (a wheel's pedal at rest) do not. Five minutes without
input let the screen sleep, once; input again holds it on, once. Why: SDL holds the screen on for as long as a window
is open, so the start screen kept an OLED lit through a whole setup (about an hour, 0.1.23, Windows) and the game
through any idle menu, while a gamepad alone never counts as activity to Windows.

Usage: uv run pytest tests/runtime/input/test_input_sdl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input_sdl.c"

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { SDL_EVENT_KEY_DOWN = 1, SDL_EVENT_KEY_UP, SDL_EVENT_MOUSE_MOTION, SDL_EVENT_MOUSE_BUTTON_DOWN,
       SDL_EVENT_MOUSE_WHEEL, SDL_EVENT_FINGER_DOWN, SDL_EVENT_GAMEPAD_BUTTON_DOWN, SDL_EVENT_GAMEPAD_AXIS_MOTION,
       SDL_EVENT_JOYSTICK_BUTTON_DOWN, SDL_EVENT_JOYSTICK_HAT_MOTION, SDL_EVENT_JOYSTICK_AXIS_MOTION,
       SDL_EVENT_WINDOW_FOCUS_LOST };
typedef union { uint32_t type; struct { uint32_t type; int16_t value; } gaxis; } SDL_Event;
static uint64_t ns;
static bool saver_on;
static int enables, disables;
static uint64_t plat_now_ns(void) { return ns; }
static bool SDL_ScreenSaverEnabled(void) { return saver_on; }
static bool SDL_EnableScreenSaver(void) { saver_on = true; enables++; return true; }
static bool SDL_DisableScreenSaver(void) { saver_on = false; disables++; return true; }
static void rt_log(const char *fmt, ...) { (void)fmt; }

#include "pieces.inc"

#define MINUTE 60000000000ull

static SDL_Event ev(uint32_t type) {
    SDL_Event e = {.type = type};
    return e;
}

static SDL_Event stick(int16_t v) {
    SDL_Event e = {.gaxis = {SDL_EVENT_GAMEPAD_AXIS_MOTION, v}};
    return e;
}

static int wakes(SDL_Event e) { return wakes_screen(&e); }

int main(void) {
    assert(wakes(ev(SDL_EVENT_KEY_DOWN)) && wakes(ev(SDL_EVENT_MOUSE_MOTION)) && wakes(ev(SDL_EVENT_MOUSE_BUTTON_DOWN)));
    assert(wakes(ev(SDL_EVENT_MOUSE_WHEEL)) && wakes(ev(SDL_EVENT_FINGER_DOWN)));
    assert(wakes(ev(SDL_EVENT_GAMEPAD_BUTTON_DOWN)) && wakes(ev(SDL_EVENT_JOYSTICK_BUTTON_DOWN)));
    assert(wakes(ev(SDL_EVENT_JOYSTICK_HAT_MOTION)));
    assert(wakes(stick(20000)) && wakes(stick(-20000)));
    assert(!wakes(stick(500)) && !wakes(stick(-11000)));
    assert(!wakes(ev(SDL_EVENT_JOYSTICK_AXIS_MOTION)) && !wakes(ev(SDL_EVENT_KEY_UP)));
    assert(!wakes(ev(SDL_EVENT_WINDOW_FOCUS_LOST)));

    ns = 10 * MINUTE;
    input_sdl_screen_keep();
    assert(!enables && !disables);
    ns += 5 * MINUTE - 1000000;
    input_sdl_screen_keep();
    assert(!enables);
    ns += 1000000;
    input_sdl_screen_keep();
    assert(enables == 1 && saver_on);
    ns += MINUTE;
    input_sdl_screen_keep();
    assert(enables == 1 && !disables);

    SDL_Event e = stick(20000);
    note_input(&e);
    input_sdl_screen_keep();
    assert(disables == 1 && !saver_on);
    input_sdl_screen_keep();
    assert(disables == 1);

    e = stick(500);
    ns += 5 * MINUTE;
    note_input(&e);
    input_sdl_screen_keep();
    assert(enables == 2 && saver_on);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("static int wakes_screen(", "static uint64_t now_ms(", "static void note_input(",
             "void input_sdl_screen_keep(")
    pieces = srccut.between(SOURCE, "enum { SCREEN_IDLE_MS", "static int wakes_screen(")
    pieces += "".join(srccut.function(SOURCE, h) for h in heads)
    return srccut.build(tmp_path_factory.mktemp("input_sdl"), HARNESS, {"pieces.inc": pieces},
                        flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip


def test_the_screen_sleeps_only_without_input(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
