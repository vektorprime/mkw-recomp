"""Turbo clock idle fast path and monotonic rate transitions (runtime/core/hacks/turbo.c), built whole with stubs:

- when turbo has never been activated (clk.seq == 0), turbo_clock(real) returns real directly on the fast path.
- when turbo turns on (e.g. 4x) and later turns off (1x), the guest clock accelerates and never steps backwards.

Usage: uv run pytest tests/runtime/core/hacks/test_turbo.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/turbo.c"

HARNESS = r"""
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { HACK_KEY_TURBO = 0 };
static const char *g_mode = "off";
static int g_speed = 4;
static uint64_t g_real_ticks = 1000;

static int hacks_locked(void) { return 0; }
static const char *cfg_value(const char *k) { return !strcmp(k, "MKW_TURBO") ? g_mode : ""; }
static int cfg_int(const char *k) { return !strcmp(k, "MKW_TURBO_SPEED") ? g_speed : 1; }
static int input_hack_key(int k) { (void)k; return 0; }
static int64_t seqwatch_since_us(void) { return -1; }
static uint64_t rt_ticks_real(void) { return g_real_ticks; }
static void rt_log(const char *fmt, ...) { (void)fmt; }

#include "turbo.inc"

int main(void) {
    // Idle fast path: seq == 0 returns real directly.
    assert(atomic_load(&clk.seq) == 0);
    assert(turbo_clock(12345) == 12345);
    assert(turbo_clock(0) == 0);

    // Poll while off: seq stays 0.
    turbo_poll();
    assert(atomic_load(&clk.seq) == 0 && turbo_speed() == 1);
    assert(turbo_clock(50000) == 50000);

    // Activate 4x turbo at real=1000.
    g_mode = "on";
    g_real_ticks = 1000;
    turbo_poll();
    assert(atomic_load(&clk.seq) == 2 && turbo_speed() == 4);
    assert(turbo_clock(1000) == 1000);
    assert(turbo_clock(1100) == 1400);
    // A tick read slightly before the transition does not step backward.
    assert(turbo_clock(990) == 1000);

    // Turn off turbo at real=1200 (v0 = 1000 + 200*4 = 1800).
    g_mode = "off";
    g_real_ticks = 1200;
    turbo_poll();
    assert(turbo_speed() == 1);
    assert(turbo_clock(1200) == 1800);
    assert(turbo_clock(1250) == 1850);

    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "input.h"', 1)[1]
    return srccut.build(
        tmp_path_factory.mktemp("turbo"),
        HARNESS,
        {"turbo.inc": body},
        flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"),
    )


def test_turbo_clock_idle_fast_path_and_transitions(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
