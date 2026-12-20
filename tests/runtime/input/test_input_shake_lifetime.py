"""Shake input survives controller changes only when the keyboard still holds it.

Usage: uv run pytest tests/runtime/input/test_input_shake_lifetime.py
"""
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#define INPUT_MAX_PLAYERS 8
#define INPUT_SHAKE_BIT (1ull << 20)
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint64_t now = 100;
static uint64_t plat_now_ns(void) { return now; }
#include "shake.inc"
int main(void) {
    uint64_t b = INPUT_SHAKE_BIT, old = shake_generation(0);
    shake_take(0, &b, 0, 1, 0, old);
    assert(b == 0 && input_shake_ns(0) >= 0);
    shake_pad_lost(0);
    assert(input_shake_ns(0) == -1);
    b = INPUT_SHAKE_BIT;
    shake_take(0, &b, 0, 1, 0, old);
    assert(input_shake_ns(0) == -1);
    uint64_t current = shake_generation(0);
    b = INPUT_SHAKE_BIT;
    shake_take(0, &b, 0, 1, 0, current);
    assert(input_shake_ns(0) >= 0);
    b = 0;
    shake_take(0, &b, 0, 0, 0, old);
    assert(input_shake_ns(0) >= 0);  /* an old release cannot cancel the new controller */
    b = INPUT_SHAKE_BIT;
    shake_take(0, &b, 0, 1, 1, current);
    now = 200;
    shake_pad_lost(0);
    assert(input_shake_ns(0) == 99);
    b = 0;
    shake_take(0, &b, 0, 0, 0, shake_generation(0));
    assert(input_shake_ns(0) == -1);
    b = INPUT_SHAKE_BIT;
    shake_take(1, &b, 0, 1, 0, shake_generation(1));
    b = INPUT_SHAKE_BIT;
    shake_take(2, &b, 0, 1, 0, shake_generation(2));
    shake_pad_lost(1);
    shake_pad_lost(2); /* both sides of a controller trade */
    assert(input_shake_ns(1) == -1 && input_shake_ns(2) == -1);
    assert(input_shake_ns(-1) == -1 && input_shake_ns(8) == -1);
    puts("ok");
    return 0;
}
"""


def test_shake_disconnect_and_old_snapshot(tmp_path: Path) -> None:
    state = srccut.between(SOURCE, "// A leaf lock: a pad generation", "// What the pads' thread publishes")
    functions = srccut.function(SOURCE, "static void shake_take(") + srccut.function(SOURCE, "int64_t input_shake_ns(")
    exe = srccut.build(tmp_path, HARNESS, {"shake.inc": state + functions}, flags=("-std=gnu11", "-Wall", "-Werror"))
    result = srccut.run(exe)
    assert result.returncode == 0 and result.stdout == "ok\n", result.stdout + result.stderr
