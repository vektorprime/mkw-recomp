"""The ASTC direct store's check at start (runtime/gfx/vk/tex/vk_astc_check.c), cut from the source with the GPU stubbed.

The check writes a few textures both ways on the player's driver and keeps the copy for each shape that differs. The
comparison is the GPU's (--probe-astc); here a fake driver answers it, and what is tested is the decision:

- until the check answers, no shape takes the store (an image made then keeps the copy for good);
- a driver that misplaces BC arrays with mipmaps, as NVIDIA's 616.56 did (#1188: the ground drew as strips), keeps the
  copy for those alone; one layer, one level over several layers and RGBA8 keep the store;
- a driver that stores like the copy gets it everywhere, which a rule by driver could not give (#1217, #925, #1190);
- no BC re-encoding, or a check that could not run, keeps the copy for that shape.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_astc_check.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_astc_check.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static uint64_t plat_now_ns(void) { return 0; }
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f);
    vfprintf(stderr, f, a);
    va_end(a);
    fputc('\n', stderr);
}
typedef struct { uint32_t subs, bad, levels; char why[128]; } VkAstcStoreResult;

// The fake driver: 'n' misplaces BC arrays with mipmaps (NVIDIA 616.56), 'g' stores like the copy, 'f' cannot check
static char driver = 'g';
static int bc7 = 1;
static int vk_astc_bc7(void) { return bc7; }
static int vk_astc_store_compare(uint32_t bw, uint32_t w0, uint32_t h0, uint32_t layers, uint32_t levels, int kind,
                                 VkAstcStoreResult *r, void (*say)(void *, const char *), void *ctx) {
    (void)bw, (void)w0, (void)h0, (void)say, (void)ctx;
    memset(r, 0, sizeof *r);
    if (driver == 'f') return snprintf(r->why, sizeof r->why, "image 1 not made"), 0;
    r->levels = levels ? levels : 7, r->subs = r->levels * layers;
    if (driver == 'n' && kind && layers > 1 && r->levels > 1) r->bad = r->subs - 3;
    return 1;
}

#include "decision.inc"
#include "thread.inc"
#include "shape.inc"

int main(int argc, char **argv) {   // DRIVER BC7 RUN [LEVELS LAYERS BC]...: the answer for each shape
    driver = argv[1][0], bc7 = atoi(argv[2]);
    if (argv[3][0] == '1') check_thread(NULL);
    for (int i = 4; i + 2 < argc; i += 3)
        printf("%d", vk_astc_store_shape_ok((uint32_t)atoi(argv[i]), (uint32_t)atoi(argv[i + 1]), atoi(argv[i + 2])));
    printf("\n");
    return 0;
}
"""

# (levels, layers, bc): a BC array with mipmaps, one layer with them, one level over layers, a lone BC image, RGBA8
SHAPES = [(7, 3, 1), (11, 4, 1), (7, 1, 1), (1, 4, 1), (1, 1, 1), (1, 1, 0), (7, 3, 0)]


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    decision = srccut.between(
        SOURCE,
        "enum { CAT_BC_ARRAY_MIPS",
        "// ---------------------------------------------------------------- one shape",
    )
    thread = srccut.between(
        SOURCE,
        "static const struct { uint32_t bw, w, h, layers, levels; int kind, cat; } checks[]",
        "void vk_astc_store_check_start(void)",
    )
    shape = srccut.function(SOURCE, "int vk_astc_store_shape_ok(uint32_t levels, uint32_t layers, int bc)")
    return srccut.build(
        tmp_path_factory.mktemp("astc_check"),
        HARNESS,
        {"decision.inc": decision, "thread.inc": thread, "shape.inc": shape},
    )


def answers(exe: Path, driver: str, bc7: int, run: int) -> str:
    args = [str(v) for s in SHAPES for v in s]
    r = srccut.run(exe, driver, str(bc7), str(run), *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_before_the_answer_every_shape_keeps_the_copy(exe: Path) -> None:
    assert answers(exe, "g", 1, 0) == "0000000"


def test_a_driver_that_misplaces_bc_arrays_with_mipmaps_keeps_the_copy_for_them_alone(exe: Path) -> None:
    assert answers(exe, "n", 1, 1) == "0011111"  # #1188


def test_a_driver_that_stores_like_the_copy_gets_it_everywhere(exe: Path) -> None:
    assert answers(exe, "g", 1, 1) == "1111111"  # also on NVIDIA's driver, were it fixed


def test_without_bc_re_encoding_only_rgba8_takes_the_store(exe: Path) -> None:
    assert answers(exe, "g", 0, 1) == "0000011"


def test_a_check_that_cannot_run_keeps_the_copy(exe: Path) -> None:
    assert answers(exe, "f", 1, 1) == "0000000"
