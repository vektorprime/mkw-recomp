"""The alpha scan that makes an ASTC texture BC1 or BC7 (runtime/gfx/vk/tex/vk_tex_alpha.c), cut from the real source
with the worker pool counted:

- the textures of a batch of first uses are scanned in one job (one each woke every worker 140-530 times in a frame),
  each named once however many slots name it, and tex_bc1_ok then answers for them without a job of its own.
- the answers are the ones a texture scanned alone gets: 1 when no block has alpha below 1 and one is not padding.
- textures a scan would not settle (4096 texels or more, under 256x256, no storage, GPU-only, sparse) are left out.
- a texture not in the batch, and any after its end, is scanned on its own; alpha in its first piece wakes no worker.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_alpha.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_alpha.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t width, height, flags; int format; } nvn_texdesc;
typedef struct { nvn_texdesc d; const uint8_t *mem; struct { uint64_t size; } L; } tex_t;
typedef struct { int astc_bw, astc_bh, astc_bc7; } TexVkFormat;
#define NVN_TEXTURE_FLAGS_SPARSE 4
#define BC7_MIN_TEXELS (256u * 256u)
enum { TT_ALPHA };
static uint64_t gpu_only;
static int nvn_gpu_only(uint64_t a) { return a == gpu_only; }
static int tex_vk_format(int f, TexVkFormat *o) { *o = (TexVkFormat){8, 8, f}; return 1; }   // format: astc_bc7
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static uint64_t tt_begin(void) { return 0; }
static void tt_end(int k, uint64_t t) { (void)k, (void)t; }
static uint64_t plat_now_ns(void) { return 0; }
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
static int jobs;
typedef void TexParFn(void *ctx, uint32_t i);
static void tex_par_for(uint32_t n, TexParFn *fn, void *ctx) {   // backwards: the workers take pieces in any order
    jobs++;
    while (n) fn(ctx, --n);
}
// a block of alpha mode 12 (bits 13-16 of a one-partition block) with alpha 1 when its byte 8 is 1
static int astc_block_alpha_one(const uint8_t *b, uint32_t bw, uint32_t bh) { (void)bw, (void)bh; return b[8] == 1; }

#include "alpha.inc"

enum { N = 40 };
static uint8_t *mem[N];
static tex_t t[N];

// kind 0: modes without alpha; 1: alpha modes, all 1; 2: one block below 1 at the end; 3: only padding; 4: at its start
static void make(int i, int kind, uint64_t size) {
    mem[i] = calloc(1, size);
    for (uint64_t at = 0; kind != 3 && at + 16 <= size; at += 16) {
        if (at / 16 % 5 == 4) continue;   // padding
        uint64_t lo = 0x42 | (uint64_t)(kind ? 12 : 8) << 13;
        memcpy(mem[i] + at, &lo, 8);
        mem[i][at + 8] = kind != 0;
    }
    if (kind == 2) mem[i][(size / 16 - 1) / 5 * 5 * 16 + 8] = 2;
    if (kind == 4) mem[i][8] = 2;
    t[i] = (tex_t){{512, 512, 0, 1}, mem[i], {size}};
}

int main(void) {
    static const int want[5] = {1, 1, 0, 0, 0};
    TexVkFormat f = {8, 8, 1};
    int alone[N];
    for (int i = 0; i < N; i++) make(i, i % 5, 16384u * (uint32_t)(1 + i % 7) + 16u * (uint32_t)(i % 3));
    for (int i = 0; i < N; i++) {
        jobs = 0;
        alone[i] = tex_bc1_ok(&t[i], (uintptr_t)mem[i], &f);
        if (alone[i] != want[i % 5]) return printf("texture %d alone: %d\n", i, alone[i]), 1;
        if (jobs > 1 || (jobs && i % 5 == 4)) return printf("texture %d alone: %d jobs\n", i, jobs), 1;
    }
    tex_t other = t[1];   // left out of the batch
    other.d.flags = NVN_TEXTURE_FLAGS_SPARSE;
    tex_t large = t[1], little = t[1], none = t[1], bc = t[1];
    large.d.width = 4096, little.d.width = 64, none.mem = NULL, bc.d.format = 0;
    jobs = 0;
    for (int k = 0; k < 2; k++)   // each named by two slots
        for (int i = 0; i < N - 1; i++) tex_alpha_ahead_add(&t[i]);
    int n = A.n;
    gpu_only = (uintptr_t)mem[N - 1];
    tex_alpha_ahead_add(&t[N - 1]), tex_alpha_ahead_add(&other), tex_alpha_ahead_add(&large);
    tex_alpha_ahead_add(&little), tex_alpha_ahead_add(&none), tex_alpha_ahead_add(&bc);
    gpu_only = 0;
    if (n != N - 1 || A.n != n) return printf("%d, then %d textures in the batch\n", n, A.n), 1;
    tex_alpha_ahead_run();
    if (jobs != 1) return printf("%d jobs for the batch\n", jobs), 1;
    for (int k = 0; k < 2; k++)
        for (int i = 0; i < N - 1; i++) {   // in order, then in another
            int j = k ? (i * 7) % (N - 1) : i;
            if (tex_bc1_ok(&t[j], (uintptr_t)mem[j], &f) != alone[j]) return printf("texture %d in the batch\n", j), 1;
        }
    if (jobs != 1) return printf("%d jobs after the batch's answers\n", jobs), 1;
    make(N - 1, 1, 65536);
    if (!tex_bc1_ok(&t[N - 1], (uintptr_t)mem[N - 1], &f) || jobs != 2) return printf("outside the batch\n"), 1;
    tex_alpha_ahead_end();
    mem[6][8] = 2;   // written since: the batch's answer is not kept
    if (tex_bc1_ok(&t[6], (uintptr_t)mem[6], &f)) return printf("an answer outlived its batch\n"), 1;
    puts("ok");
    return 0;
}
"""


def test_a_batch_is_scanned_in_one_job(tmp_path: Path) -> None:
    cut = SOURCE.read_text().split('#include "platform/platform.h"', 1)[1]
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"alpha.inc": cut}))
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
