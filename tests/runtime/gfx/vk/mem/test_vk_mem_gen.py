"""Double-buffered gen_drain, consecutive stamp coalescing, and batched write-watch snapshot checks in runtime/gfx/vk/mem/vk_mem_gen.c.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_gen.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_gen.c"


DRAIN_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static PlatMutex gen_lock;
static uint32_t gen_now = 1;
static int gstamp_held, stamp_calls, saw_held_during_stamp;
static int trylock_ok = 0;

static int nvn_gpu_only(uint64_t a) { (void)a; return 0; }
static void mem_marks_covered(uint64_t a, uint64_t sz) { (void)a, (void)sz; }
static int plat_mutex_trylock(PlatMutex *m) { (void)m; return trylock_ok; }
static void plat_mutex_lock(PlatMutex *m) { if (m != &gen_lock) gstamp_held = 1; }
static void plat_mutex_unlock(PlatMutex *m) { if (m != &gen_lock) gstamp_held = 0; }
static void vk_mem_grow(void **p, int *cap, size_t sz) {
    *cap = *cap ? *cap * 2 : 4;
    *p = realloc(*p, (size_t)*cap * sz);
}
static void stamp_range(uint64_t lo, uint64_t hi, uint32_t g, int cpu) {
    (void)lo, (void)hi, (void)g, (void)cpu;
    stamp_calls++;
    if (gstamp_held) saw_held_during_stamp++;
}

#include "drain.inc"

int main(void) {
    // Contended gen_lock: duplicate consecutive stamps coalesce; gen_drain stamps without holding gstamp_lock
    written_stamp(0x1000, 0x1000, 1);
    written_stamp(0x1000, 0x1000, 1);   // coalesced
    written_stamp(0x2000, 0x1000, 0);
    gen_drain();
    printf("%d %d %u %d\n", stamp_calls, saw_held_during_stamp, gen_now, ngstamp);
    return 0;
}
"""


BATCH_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
enum { REG_SHIFT = 21, SNAP_SHIFT = 21, SNAP_REGIONS = 16, GEN_PAGE_SHIFT = 12, WW_CHANGED = 1, WW_TEX = 2 };

static PlatMutex gen_lock;
static uint32_t gen_now = 10;
int ww_who;
static uint64_t gen_pages[4];
static uint32_t page_gen[4];
static uint32_t snap_at[SNAP_REGIONS], reg_max[SNAP_REGIONS], reg_tex[SNAP_REGIONS], ww_ep = 1;
static uint8_t snap_untracked[SNAP_REGIONS];
static int ww_vol_mode;
uint64_t n_snap_checks, n_snap_calls, n_snap_untracked;
static int is_frozen = 1;
static int sh_locks, sh_unlocks, ex_locks, ex_unlocks, ww_calls, snap_reg_calls;
static uint64_t ww_ret;
static int inject_on_ex_at;
static void inject_write(void) { reg_max[1] = page_gen[0] = ++gen_now; }

static uint64_t snap_regions(uint64_t r0, uint64_t r1, uint32_t epoch) {
    snap_reg_calls++;
    for (uint64_t r = r0; r <= r1; r++) snap_at[r] = epoch;
    gen_now++;
    return 1;
}

static void gen_lock_s(void) { sh_locks++; }
static void gen_lock_x(void) {
    ex_locks++;
    if (inject_on_ex_at && ex_locks == inject_on_ex_at) {
        inject_on_ex_at = 0;
        inject_write();
    }
}
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; sh_unlocks++; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; ex_unlocks++; }
static int mem_frozen(uint64_t a) { (void)a; return is_frozen; }
static uint64_t ww_query(uint64_t lo, uint64_t sz) {
    (void)lo, (void)sz;
    ww_calls++;
    return ww_ret;
}
static void stamp_page(uint64_t a, uint32_t g, int cpu) {
    (void)cpu;
    uint64_t idx = (a >> GEN_PAGE_SHIFT) & 3;
    page_gen[idx] = g;
}
static uint32_t *gen_slot(uint64_t a, int create) {
    (void)create;
    return &page_gen[(a >> GEN_PAGE_SHIFT) & 3];
}

#include "changed.inc"

int main(int argc, char **argv) {
    (void)argc;
    uint32_t now = 0;
    if (!strcmp(argv[1], "frozen_clean")) {
        is_frozen = 1;
        page_gen[0] = 5;
        int ch = vk_mem_changed(0x200000, 0x1000, 5, &now);
        printf("%d %u %u %d %d %d %d %d\n", ch, now, gen_now, sh_locks, sh_unlocks, ex_locks, ex_unlocks, ww_calls);
    } else if (!strcmp(argv[1], "frozen_dirty")) {
        is_frozen = 1;
        page_gen[0] = 8;
        int ch = vk_mem_changed(0x200000, 0x1000, 5, &now);
        printf("%d %u %u %d %d %d %d %d\n", ch, now, gen_now, sh_locks, sh_unlocks, ex_locks, ex_unlocks, ww_calls);
    } else if (!strcmp(argv[1], "batch_clean")) {
        // 3 already-snapped regions: 1 shared lock, 0 exclusive locks, 0 snap_regions calls
        snap_at[1] = snap_at[2] = snap_at[3] = 7;
        reg_max[1] = 4, reg_max[2] = 6, reg_max[3] = 4;
        page_gen[0] = 6;
        uint64_t addrs[3] = {1ull << 21, 2ull << 21, 3ull << 21};
        uint64_t sizes[3] = {4096, 4096, 4096};
        uint32_t sinces[3] = {5, 5, 5};
        int8_t ch[3] = {9, 9, 9};
        vk_mem_changed_snap_batch(addrs, sizes, sinces, 7, 3, &now, ch);
        printf("%d %d %d %u %d %d %d\n", ch[0], ch[1], ch[2], now, sh_locks, ex_locks, snap_reg_calls);
    } else if (!strcmp(argv[1], "batch_mixed")) {
        // region 1 already snapped (clean), region 2 unsnapped -> 1 shared + 1 exclusive lock
        snap_at[1] = 7, snap_at[2] = 0;
        reg_max[1] = 4, reg_max[2] = 4;
        uint64_t addrs[2] = {1ull << 21, 2ull << 21};
        uint64_t sizes[2] = {4096, 4096};
        uint32_t sinces[2] = {5, 5};
        int8_t ch[2] = {9, 9};
        vk_mem_changed_snap_batch(addrs, sizes, sinces, 7, 2, &now, ch);
        printf("%d %d %u %d %d %d\n", ch[0], ch[1], now, sh_locks, ex_locks, snap_reg_calls);
    } else if (!strcmp(argv[1], "batch_upgrade_write") || !strcmp(argv[1], "batch_no_epoch_write") ||
               !strcmp(argv[1], "batch_fallback_write")) {
        // The first texture is clean. A stamp arrives while checking a later texture;
        // the common watermark must not acknowledge that unobserved write.
        int no_epoch = !strcmp(argv[1], "batch_no_epoch_write");
        int fallback = !strcmp(argv[1], "batch_fallback_write");
        snap_at[1] = 7;
        reg_max[1] = page_gen[0] = 4;
        uint64_t addrs[2] = {1ull << 21, (2ull << 21) + 4096};
        if (fallback) addrs[1] = (SNAP_REGIONS * (1ull << 21)) + 4096;
        uint64_t sizes[2] = {4096, 4096};
        uint32_t sinces[2] = {5, 5};
        int8_t ch[2] = {9, 9};
        inject_on_ex_at = no_epoch ? 2 : 1;
        vk_mem_changed_snap_batch(addrs, sizes, sinces, no_epoch ? 0 : 7, 2, &now, ch);
        int conservative = now < page_gen[0];
        sinces[0] = now;
        vk_mem_changed_snap_batch(addrs, sizes, sinces, 8, 1, &now, ch);
        printf("%d %d\n", conservative, ch[0]);
    }
    return 0;
}
"""


def test_gen_drain_double_buffers_and_coalesces(tmp_path: Path) -> None:
    cuts = {
        "drain.inc": srccut.between(SOURCE, "typedef struct { uint64_t lo, hi; int cpu; } GStamp;", "void gen_lock_x(")
        + srccut.function(SOURCE, "static void written_stamp(")
    }
    exe = srccut.build(tmp_path, DRAIN_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2 0 3 0"


@pytest.fixture(scope="module")
def batch_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "changed.inc": srccut.function(SOURCE, "int vk_mem_changed(")
        + srccut.function(SOURCE, "void vk_mem_changed_snap_batch(")
    }
    return srccut.build(tmp_path_factory.mktemp("vk_mem_gen"), BATCH_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("case", "want"),
    [
        ("frozen_clean", "0 11 11 0 0 1 1 0"),  # frozen skips ww_query and reports clean
        ("frozen_dirty", "1 11 11 0 0 1 1 0"),  # frozen skips ww_query and still detects stamped page > since
        ("batch_clean", "0 1 0 10 1 0 0"),      # 3 slots checked under 1 shared lock, 0 exclusive locks
        ("batch_mixed", "0 0 10 1 1 1"),        # 1 shared + 1 exclusive lock for the unsnapped region
    ],
)
def test_vk_mem_changed_snap_batch(batch_exe: Path, case: str, want: str) -> None:
    r = srccut.run(batch_exe, case)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == want


@pytest.mark.parametrize("case", ["batch_upgrade_write", "batch_no_epoch_write", "batch_fallback_write"])
def test_batch_watermark_does_not_skip_concurrent_writes(batch_exe: Path, case: str) -> None:
    r = srccut.run(batch_exe, case)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "1 1"  # watermark precedes the stamp; the next epoch still detects it
