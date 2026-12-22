"""The deswizzles of vk_tex_upload.c that go to the texture workers together, cut from the real source with the pool
counted and a deswizzle that writes where each byte came from:

- uploads that put theirs off (tex_up_later, a batch of first uses) leave the staging as it is until
  vk_texture_deswizzle_later, which fills all of it in one job with the bytes of an upload done at once; a second call
  has nothing to do. A frame's 140-720 new textures took 6-16 ms one after the other on the replay thread.
- a level without a CPU layout is uploaded as zeros either way.
- a terrain copy's blocks (box_copy) go in bands of whole block rows, every row of every layer once; one under 512 KiB
  stays on its caller, and one part that fails fails the copy.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_upload_later.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_upload.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int format, target; uint32_t rows; } nvn_texdesc;
typedef struct { nvn_texdesc d; const uint8_t *mem; } tex_t;
typedef struct { tex_t t; struct { uint64_t addr; } pub; } Tex;
enum { TT_DESW };
static uint64_t tt_begin(void) { return 0; }
static void tt_end(int k, uint64_t t) { (void)k, (void)t; }
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
static int logged;
static void log_limited(volatile int32_t *n, const char *f, ...) { (void)n, (void)f; logged++; }
static int jobs;
typedef void TexParFn(void *ctx, uint32_t i);
static void tex_par_for(uint32_t n, TexParFn *fn, void *ctx) {
    jobs++;
    while (n) fn(ctx, --n);
}
static int nvn_deswizzle(const nvn_texdesc *d, unsigned level, unsigned layer, const void *src, void *dst, size_t pitch) {
    (void)level, (void)layer;
    if (d->target == 9) return memset(dst, 0xCC, pitch), -1;   // half done, then found wanting
    for (uint32_t r = 0; r < d->rows; r++) memset((uint8_t *)dst + r * pitch, *(const uint8_t *)src + (int)r, pitch);
    return 0;
}
static int nvn_deswizzle_rows(const nvn_texdesc *d, unsigned level, unsigned layer, const void *src, void *dst,
                              size_t pitch, uint32_t r0, uint32_t r1, uint32_t *n) {
    (void)level, (void)layer, (void)n;
    for (uint32_t r = r0; r < r1 && r < d->rows; r++)
        memset((uint8_t *)dst + r * pitch, *(const uint8_t *)src + (int)r, pitch);
    return 0;
}
static uint8_t hit[4][4096];
static int fail_row = -1;
static int nvn_texels_box(const nvn_texdesc *d, unsigned level, unsigned layer, uint32_t x, uint32_t y, uint32_t z,
                          uint32_t wb, uint32_t h, void *storage, void *rows, size_t pitch, int to_linear) {
    (void)d, (void)storage, (void)z;
    if (level != 2 || x != 48 || !to_linear || wb != pitch) return -1;
    for (uint32_t r = 0; r < h; r++) {
        if ((int)(y + r) == fail_row) return -1;
        hit[layer][y + r]++;
        memset((uint8_t *)rows + r * pitch, (int)(layer * 50 + y + r), wb);
    }
    return 0;
}

#include "later.inc"
#include "box.inc"

static UpPart *parts(const Tex *e, uint8_t *stg, uint32_t pitch, uint32_t band, uint32_t *items) {
    UpPart *q = calloc(2, sizeof *q);   // one level in bands, one as a whole
    q[0] = (UpPart){.dst = stg, .size = (size_t)pitch * e->t.d.rows, .pitch = pitch, .band = band};
    *items = (e->t.d.rows + band - 1) / band;
    q[1] = (UpPart){.dst = stg + q[0].size, .size = q[0].size, .pitch = pitch, .first = (*items)++};
    return q;
}

int main(void) {
    enum { N = 30, ROWS = 37, PITCH = 48, SIZE = 2 * ROWS * PITCH };
    static uint8_t now[N][SIZE], put[N][SIZE], mem[N];
    Tex e[N];
    memset(put, 0xEE, sizeof put);
    for (int i = 0; i < N; i++) {
        mem[i] = (uint8_t)(i * 3);
        e[i] = (Tex){{{1, i == 11 ? 9 : 1, ROWS}, &mem[i]}, {(uint64_t)i}};
        uint32_t items;
        UpPart *q = parts(&e[i], now[i], PITCH, 1 + (uint32_t)i % 9, &items);
        UpJob job = {&e[i].t.d, e[i].t.mem, q, 2};
        for (uint32_t k = 0; k < items; k++) up_deswizzle(&job, k);
        for (int k = 0; k < 2; k++) up_bad(&e[i].t.d, 0, &q[k]);
        free(q);
        q = parts(&e[i], put[i], PITCH, 1 + (uint32_t)i % 9, &items);
        later_add(&e[i], q, 2, items);
    }
    for (int i = 0; i < SIZE; i++) if (now[11][ROWS * PITCH + i % (ROWS * PITCH)]) return puts("a bad level is not zeros"), 1;
    for (size_t i = 0; i < sizeof put; i++) if (((uint8_t *)put)[i] != 0xEE) return puts("not put off"), 1;
    logged = 0;
    memset(e, 0, sizeof e);   // the entries may be gone by then
    vk_texture_deswizzle_later();
    if (jobs != 1 || logged != 1) return printf("%d jobs, %d levels without a layout\n", jobs, logged), 1;
    if (memcmp(now, put, sizeof put)) return puts("other bytes than at once"), 1;
    vk_texture_deswizzle_later();
    if (jobs != 1) return puts("a job for nothing"), 1;

    enum { RB = 1024, BR = 700, L = 3 };
    static uint8_t dst[L][BR][RB];
    tex_t src = {{1, 1, 0}, NULL};
    jobs = 0;
    if (!box_copy(&src, 2, 1, L, 48, 5, RB, BR, &dst[0][0][0]) || jobs != 1) return printf("box: %d jobs\n", jobs), 1;
    for (int l = 0; l < L; l++)
        for (int r = 0; r < BR; r++)
            if (hit[l + 1][r + 5] != 1 || dst[l][r][0] != (uint8_t)((l + 1) * 50 + r + 5) || dst[l][r][RB - 1] != dst[l][r][0])
                return printf("box: layer %d row %d\n", l, r), 1;
    fail_row = 600;
    if (box_copy(&src, 2, 1, L, 48, 5, RB, BR, &dst[0][0][0])) return puts("box: a failed part"), 1;
    fail_row = -1, jobs = 0;
    if (!box_copy(&src, 2, 0, L, 48, 0, RB, 100, &dst[0][0][0]) || jobs) return puts("box: a small one"), 1;
    puts("ok");
    return 0;
}
"""


def test_one_job_for_a_batch_and_for_a_terrain_level(tmp_path: Path) -> None:
    cuts = {
        "later.inc": srccut.between(SOURCE, "#define UP_BAND", "static void upload_(Tex *e);"),
        "box.inc": srccut.between(SOURCE, "typedef struct {\n    const tex_t *src;", "int vk_texture_astc_copy("),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
