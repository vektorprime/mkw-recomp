"""Reverb3d 5.1 center write in runtime/audio/audio_reverb.c, cut from the real source.

Usage: uv run pytest tests/runtime/audio/test_audio_reverb.py
"""

from __future__ import annotations

import math
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/audio/audio_reverb.c"
HEADER = ROOT / "runtime/audio/audio_reverb.h"

HARNESS = r"""
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "audio_reverb.h"
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
#include "reverb.inc"

int main(void) {
    Reverb3dParam p = {
        .sample_rate = 48000,
        .channels = 6,
        .decay_time = 1.0f,
        .hf_decay_ratio = 1.0f,
        .hf_reference = 5000.0f,
        .room_gain = 0.0f,
        .reflections_gain = 0.0f,
        .reverb_gain = -12000.0f,
        .reflection_delay = 0.0f,
        .reverb_delay = 0.0f,
        .density = 50.0f,
        .diffusion = 50.0f,
        .dry_gain = 0.25f,
    };

    /* 1. Verify center channel overwrites pre-existing output buffer contents (as other channels do) */
    Reverb3d *r = audio_reverb_create(&p);
    assert(r);
    float in[6][8] = {0}, out[6][8];
    for (int c = 0; c < 6; c++)
        for (int k = 0; k < 8; k++) out[c][k] = 7.5f;
    in[4][0] = 2.0f;
    float *pin[6] = {in[0], in[1], in[2], in[3], in[4], in[5]};
    float *pout[6] = {out[0], out[1], out[2], out[3], out[4], out[5]};
    audio_reverb_process(r, pin, pout, 8);
    printf("out_center=%.6f\n", out[4][0]);

    /* In-place mix (as audio_mixer.c mix_effects does): center should overwrite with dry_gain * 4.0 = 1.0 */
    float io[6][8] = {0};
    for (int c = 0; c < 6; c++)
        for (int k = 0; k < 8; k++) io[c][k] = 4.0f;
    float *pio[6] = {io[0], io[1], io[2], io[3], io[4], io[5]};
    Reverb3d *r_io = audio_reverb_create(&p);
    assert(r_io);
    audio_reverb_process(r_io, pio, pio, 1);
    printf("inplace_center=%.6f\n", io[4][0]);

    audio_reverb_free(r);
    audio_reverb_free(r_io);
    return 0;
}
"""


def test_reverb3d_surround_center(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("typedef struct { float *data;") :]
    exe = srccut.build(
        tmp_path,
        HARNESS,
        {"reverb.inc": cut, "audio_reverb.h": HEADER.read_text(encoding="utf-8")},
        flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"),
    )
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    vals = dict(line.split("=") for line in r.stdout.strip().splitlines())
    assert math.isclose(float(vals["out_center"]), 0.5, abs_tol=1e-4)
    assert math.isclose(float(vals["inplace_center"]), 1.0, abs_tol=1e-4)
