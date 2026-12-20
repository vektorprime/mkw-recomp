"""Reverb3d surround early reflections route each delay tap to its channel and LFE.

Usage: uv run pytest tests/runtime/audio/test_audio_reverb_early.py
"""
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/audio/audio_reverb.c"
HEADER = ROOT / "runtime/audio/audio_reverb.h"

HARNESS = r"""
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "audio_reverb.h"
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
#include "reverb.inc"
int main(void) {
    const int map[20] = {4,0,0,1,1,1,1,2,2,2,1,1,1,0,0,0,0,3,3,3};
    Reverb3dParam p = {.sample_rate=48000, .channels=6, .decay_time=1, .hf_decay_ratio=1,
        .hf_reference=5000, .room_gain=0, .reflections_gain=0, .reverb_gain=-12000,
        .reflection_delay=0, .reverb_delay=0, .density=50, .diffusion=50, .dry_gain=0};
    for (int tap=0; tap<20; tap++) {
        Reverb3d *r=audio_reverb_create(&p);
        for (int i=0; i<20; i++) r->early_time[i]=2;
        r->early_time[tap]=1;
        unsigned pos=(r->pre.write + r->pre.cap - 1) % (r->pre.cap + 1);
        r->pre.data[pos]=1;
        float input[6]={0}, output[6]={0};
        float *in[6], *out[6];
        for (int c=0;c<6;c++) in[c]=&input[c],out[c]=&output[c];
        audio_reverb_process(r,in,out,1);
        for (int c=0;c<6;c++) {
            float want=(c==map[tap] || c==5) ? early_gains[tap] : 0;
            assert(fabsf(output[c]-want)<0.00001f);
        }
        audio_reverb_free(r);
    }
    return 0;
}
"""


def test_surround_reflections_route_to_mapped_channel_and_lfe(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("typedef struct { float *data;") :]
    exe = srccut.build(tmp_path, HARNESS, {"reverb.inc": cut, "audio_reverb.h": HEADER.read_text(encoding="utf-8")},
                       flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))
    result = srccut.run(exe)
    assert result.returncode == 0, result.stderr
