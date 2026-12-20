"""The shake action's motion (runtime/input/motion_fusion.c motion_shake, discussion #1203), cut from the real source
with the real MotionState of input.h:

- a controller at rest (no gyro, or motion off: ov_input.c six_fill's rest states) becomes a live, connected sensor
  while the key is held: sample times, rising sample numbers, and an acceleration and rotation that swing both ways;
- a live sensor (a DualSense, a Switch controller) keeps what it reads, with the shake added on top;
- states older than the press stay as they were, and nothing changes with the key up.

Usage: uv run pytest tests/runtime/input/test_motion_fusion.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/motion_fusion.c"

HARNESS = r"""
#define _USE_MATH_DEFINES  // M_PI: the UCRT's math.h of a Windows host's clang leaves it out without this (MinGW has it)
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "input.h"
#include "shake.inc"

static MotionState rest(void) {
    MotionState s;
    memset(&s, 0, sizeof s);
    s.acc[2] = -1;
    return s;
}

int main(void) {
    MotionState s[48];
    // at rest, held 500 ms: every state of the last 240 ms live, connected, 5 ms apart, numbered newest first
    for (int i = 0; i < 48; i++) s[i] = rest();
    motion_shake(s, 48, 500000000, 1000000000ull);
    float lo = 0, hi = 0, glo = 0, ghi = 0;
    for (int i = 0; i < 48; i++) {
        assert(s[i].attributes & 1 && s[i].delta_ns == 5000000);
        if (i) assert(s[i].sampling == s[i - 1].sampling - 1);
        lo = fminf(lo, s[i].acc[1]), hi = fmaxf(hi, s[i].acc[1]);
        glo = fminf(glo, s[i].gyro[0]), ghi = fmaxf(ghi, s[i].gyro[0]);
        assert(s[i].acc[2] == -1);   // gravity kept
    }
    printf("acc y %.2f..%.2f G, gyro x %.2f..%.2f rev/s\n", lo, hi, glo, ghi);
    assert(lo < -2 && hi > 2 && glo < -1 && ghi > 1);
    // the next read numbers its samples higher, so the game takes them as new
    MotionState t = rest();
    motion_shake(&t, 1, 520000000, 1020000000ull);
    assert(t.sampling > s[0].sampling);
    // a live sensor: its own times and numbers stay, the shake goes on top; held 12 ms, so only 3 of 4 ms states
    MotionState live[8];
    for (int i = 0; i < 8; i++) {
        live[i] = rest();
        live[i].delta_ns = 4000000, live[i].sampling = 100 - i, live[i].attributes = 1, live[i].acc[1] = 0.5f;
    }
    motion_shake(live, 8, 12000000, 0);
    for (int i = 0; i < 8; i++) assert(live[i].sampling == 100 - i && live[i].delta_ns == 4000000);
    for (int i = 4; i < 8; i++) assert(live[i].acc[1] == 0.5f && live[i].gyro[0] == 0);   // before the press
    assert(live[0].acc[1] != 0.5f);
    // the key up: nothing changes
    MotionState u = rest();
    motion_shake(&u, 1, -1, 5);
    assert(u.attributes == 0 && u.delta_ns == 0 && u.acc[1] == 0);
    puts("ok");
    return 0;
}
"""


def test_the_shake_moves_a_resting_or_live_sensor(tmp_path: Path) -> None:
    cuts = {
        "input.h": (ROOT / "runtime/input/input.h").read_text(encoding="utf-8"),
        "shake.inc": srccut.between(SOURCE, "// The shake action (discussion #1203)", "void motion_shake(")
        + srccut.function(SOURCE, "void motion_shake(MotionState *s, int n, int64_t held_ns, uint64_t now_ns)"),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("ok")
