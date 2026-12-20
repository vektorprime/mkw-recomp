"""The VRAM mirror's copy lists in runtime/gfx/vk/mem/vk_mem_mirror.c, cut from the real source with the command
buffer scripted (each vkCmdCopyBuffer printed):

- range_add joins a range to the last one when it continues it in the same pool.
- copy_ranges records one copy command per pool, its ranges sorted, overlapping and adjacent ones merged, clamped to
  the pool's size (past it nothing), towards the mirror or back.
- a shadowed pool's mirror never claims writes its shadow does not hold yet: its generation is capped at the
  shadow's before the copies, so those pages go again at the next sync (#61, 6671d96d: the menu labels drew another
  frame's glyphs).
- verify mode (MKW_MEMORY=verify) compares only pools still mirrored when its copy completes, under pool_lock tried
  and not waited for: a pool the game finalized meanwhile has its storage unmapped, and comparing it faulted in memcmp
  (#1068, `page state -1, not trapped` in a 3-player survival race).

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_mirror.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_mirror.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkBuffer, VkCommandBuffer;
typedef struct { uint64_t srcOffset, dstOffset, size; } VkBufferCopy;
typedef struct PoolRec { int id; uint64_t import_lo, import_hi; VkBuffer buf, mbuf; const void *smap; uint64_t mgen, sgen; } PoolRec;
typedef struct { PoolRec *r; uint64_t off, size; } MRange;
static void vk_mem_grow(void **p, int *cap, size_t elem) {
    *cap = *cap ? *cap * 2 : 2;
    *p = realloc(*p, (size_t)*cap * elem);
}
static VkBufferCopy *mregions;
static int cregions;
static void vkCmdCopyBuffer(VkCommandBuffer cb, VkBuffer from, VkBuffer to, uint32_t n, const VkBufferCopy *r) {
    (void)cb;
    printf("copy %d->%d", from, to);
    for (uint32_t i = 0; i < n; i++) printf(" %llx+%llx", (unsigned long long)r[i].srcOffset, (unsigned long long)r[i].size);
    printf("\n");
}
typedef int PlatMutex;
static PlatMutex gen_lock;
static void gen_lock_x(void) {}
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }

#include "ranges.inc"

static void cap_gens(MRange *a, int n) {
#include "cap.inc"
}

int main(int argc, char **argv) {
    (void)argc;
    // pool 1: 0x1000 bytes (buffers 10, mirror 11); pool 2: 0x10000 (20, 21)
    PoolRec p1 = {1, 0x100000, 0x101000, 10, 11, NULL, 0, 0}, p2 = {2, 0x200000, 0x210000, 20, 21, NULL, 0, 0};
    PoolRec *pa = &p1, *pb = &p2;
    if (pa > pb) pa = &p2, pb = &p1;   // copy_ranges orders pools by address
    MRange *a = NULL;
    int n = 0, cap = 0;
    if (!strcmp(argv[1], "add")) {
        range_add(&a, &n, &cap, &p1, 0x100, 0x100);
        range_add(&a, &n, &cap, &p1, 0x200, 0x80);   // continues it
        range_add(&a, &n, &cap, &p2, 0x280, 0x10);   // another pool
        range_add(&a, &n, &cap, &p1, 0x400, 0x10);   // a gap
        for (int i = 0; i < n; i++) printf("%d:%llx+%llx ", a[i].r->id, (unsigned long long)a[i].off, (unsigned long long)a[i].size);
        printf("\n");
    }
    if (!strcmp(argv[1], "copy")) {
        range_add(&a, &n, &cap, &p1, 0x800, 0x100);
        range_add(&a, &n, &cap, &p2, 0x40, 0x40);
        range_add(&a, &n, &cap, &p1, 0x100, 0x200);
        range_add(&a, &n, &cap, &p1, 0x200, 0x200);   // overlaps the one before
        range_add(&a, &n, &cap, &p1, 0xf80, 0x200);   // past the pool's end: clamped
        range_add(&a, &n, &cap, &p1, 0x2000, 0x10);   // wholly past it: nothing
        range_add(&a, &n, &cap, &p2, 0x80, 0x40);     // adjacent to p2's first
        uint64_t bytes = 0, copies = 0;
        int rec = copy_ranges(0, a, n, argc > 2, &bytes, &copies);
        printf("cmds %d bytes %llx regions %llu first %d\n", rec, (unsigned long long)bytes, (unsigned long long)copies,
               pa->id);
    }
    if (!strcmp(argv[1], "cap")) {
        static int shadow;
        PoolRec s1 = {1, 0, 0, 0, 0, &shadow, 9, 7}, s2 = {2, 0, 0, 0, 0, &shadow, 5, 7}, s3 = {3, 0, 0, 0, 0, NULL, 9, 0};
        MRange r[3] = {{&s1, 0, 1}, {&s2, 0, 1}, {&s3, 0, 1}};
        cap_gens(r, 3);
        printf("%llu %llu %llu\n", (unsigned long long)s1.mgen, (unsigned long long)s2.mgen, (unsigned long long)s3.mgen);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "ranges.inc": srccut.function(SOURCE, "static void range_add(")
        + srccut.function(SOURCE, "static int range_cmp(")
        + srccut.function(SOURCE, "static int copy_ranges("),
        "cap.inc": srccut.between(
            SOURCE, "    gen_lock_x();\n    for (int i = 0; i < n; i++) {", "    // #43 (RX 6650"
        ),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_mem_mirror"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_a_range_that_continues_the_last_joins_it(exe: Path) -> None:
    assert out(exe, "add") == ["1:100+180 2:280+10 1:400+10 "]


@pytest.mark.parametrize(
    ("direction", "pool1", "pool2"), [((), "11->10", "21->20"), (("to-mirror",), "10->11", "20->21")]
)
def test_one_copy_per_pool_merged_and_clamped(exe: Path, direction: tuple[str, ...], pool1: str, pool2: str) -> None:
    lines = out(exe, "copy", *direction)
    one, two = f"copy {pool1} 100+300 800+100 f80+80", f"copy {pool2} 40+80"
    assert lines[:2] == ([one, two] if lines[2].endswith("first 1") else [two, one])  # pools in address order
    assert lines[2].startswith("cmds 2 bytes 500 regions 4 ")


def test_a_shadowed_pools_mirror_claims_no_more_than_its_shadow(exe: Path) -> None:
    # #61: 9 capped at the shadow's 7; 5 kept; a pool without a shadow kept
    assert out(exe, "cap") == ["7 5 9"]


VERIFY_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
static uint8_t *pages_map(size_t n) { return VirtualAlloc(NULL, n, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE); }
static void page_unmap(uint8_t *p) { VirtualFree(p, 4096, MEM_DECOMMIT); }
#else
#include <sys/mman.h>
static uint8_t *pages_map(size_t n) {
    return mmap(NULL, n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
}
static void page_unmap(uint8_t *p) { munmap(p, 4096); }
#endif

#define GEN_PAGE_SHIFT 12
#define VERIFY_SAMPLES 64
#define VERIFY_LOG 16
typedef void *VkBuffer, *VmaAllocation, *VmaAllocator;
typedef struct { VmaAllocator vma; } VkCtx;
typedef struct PoolRec { uint64_t lo, size, import_lo, import_hi; uint32_t flags, wb_sub; } PoolRec;
typedef int PlatMutex;
static PlatMutex pool_lock;
static PoolRec **mlist;
static int nm, lock_free = 1, held;
static int64_t v_pages, v_skipped, v_mismatch;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static int plat_mutex_trylock_shared(PlatMutex *m) { (void)m; return lock_free && (held = 1); }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; held = 0; }
static void plat_add64(int64_t *v, int64_t d) { *v += d; }
static int32_t plat_inc32(volatile int32_t *v) { return ++*v; }
static void vmaDestroyBuffer(VmaAllocator a, VkBuffer b, VmaAllocation al) { (void)a, (void)b, (void)al; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static void flag_names(uint32_t f, char *out, size_t n) { (void)f; snprintf(out, n, "-"); }
static int page_dirty(uint64_t a, uint32_t mgen) { (void)a, (void)mgen; return 0; }

#include "verify.inc"

int main(int argc, char **argv) {
    (void)argc;
    // two pools of one page each; the job's copy of the mirror equals the guest bytes
    uint8_t *g = pages_map(2 * 4096);
    memset(g, 0x5a, 2 * 4096);
    static uint8_t copy[2 * 4096];
    memset(copy, 0x5a, sizeof copy);
    PoolRec a = {(uintptr_t)g, 4096, (uintptr_t)g, (uintptr_t)g + 4096, 0, 0};
    PoolRec b = {(uintptr_t)g + 4096, 4096, (uintptr_t)g + 4096, (uintptr_t)g + 8192, 0, 0};
    PoolRec *list[2] = {&a, &b};
    mlist = list, nm = 2;
    VJob *j = calloc(1, sizeof *j);
    j->map = copy, j->n = 2;
    j->s[0] = (VSample){&a, a.import_lo, 0, 4096, 0, 0};
    j->s[1] = (VSample){&b, b.import_lo, 0, 4096, 4096, 0};
    if (!strcmp(argv[1], "gone")) {   // pool b finalized after the copy: forgotten, its storage unmapped
        mlist[1] = NULL, nm = 1;
        page_unmap(g + 4096);
    }
    if (!strcmp(argv[1], "busy")) lock_free = 0;
    verify_cb(j);
    printf("%lld %lld %lld %d\n", (long long)v_pages, (long long)v_skipped, (long long)v_mismatch, held);
    return 0;
}
"""


@pytest.fixture(scope="module")
def verify_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    head = srccut.between(SOURCE, "typedef struct { PoolRec *r; uint64_t lo,", "static int ver_i;")
    cuts = {
        "verify.inc": head
        + srccut.function(SOURCE, "static int still_mirrored(")
        + srccut.function(SOURCE, "static void verify_cb(")
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_mem_verify"), VERIFY_HARNESS, cuts, flags=flags)


@pytest.mark.parametrize(
    ("case", "want"),
    [
        ("live", ["2 0 0 0"]),  # both pages compared, the lock let go
        ("gone", ["1 1 0 0"]),  # #1068: the finalized pool skipped, not read
        ("busy", ["0 2 0 0"]),  # pool_lock busy: the job skipped, never waited for
    ],
)
def test_verify_compares_only_pools_still_mirrored(verify_exe: Path, case: str, want: list[str]) -> None:
    assert out(verify_exe, case) == want


USE_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatMutex;
typedef int VkBuffer;
enum { MS_NONE = 0, MS_ON = 1, MS_REFUSED = 2 };
typedef struct PoolRec { uint8_t mstate; VkBuffer mbuf; uint32_t acc_sub; } PoolRec;
typedef struct { PoolRec *pool; VkBuffer buffer; } VkMemSpan;

static PlatMutex use_lock;
static uint32_t msub = 7;
static int use_locks, stripe_locks, create_calls, sync_calls;
static int create_ok = 1;

static void plat_mutex_lock(PlatMutex *m) {
    if (m == &use_lock) use_locks++;
    else stripe_locks++;
}
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void mirror_create(PoolRec *r) {
    create_calls++;
    r->acc_sub = msub;
    r->mstate = create_ok ? MS_ON : MS_REFUSED;
}
static void mirror_sync(PoolRec *r) {
    sync_calls++;
    r->acc_sub = msub;
}

#include "use.inc"

int main(void) {
    // 1. MS_REFUSED pool returns immediately without touching use_lock or sync_stripes
    PoolRec ref = {MS_REFUSED, 0, 0};
    VkMemSpan sp = {&ref, 99};
    vk_mem_use(&sp);
    if (sp.buffer != 99 || use_locks != 0 || stripe_locks != 0) return 1;

    // 2. MS_ON pool already synced in msub takes no locks
    PoolRec hot = {MS_ON, 42, 7};
    sp = (VkMemSpan){&hot, 0};
    vk_mem_use(&sp);
    if (sp.buffer != 42 || use_locks != 0 || stripe_locks != 0 || sync_calls != 0) return 2;

    // 3. MS_ON pool needing sync takes sync_stripe, NOT use_lock
    PoolRec stale = {MS_ON, 55, 6};
    sp = (VkMemSpan){&stale, 0};
    vk_mem_use(&sp);
    if (sp.buffer != 55 || use_locks != 0 || stripe_locks != 1 || sync_calls != 1) return 3;

    // 4. MS_NONE pool takes use_lock to create, then no stripe lock since acc_sub == msub
    PoolRec fresh = {MS_NONE, 77, 0};
    sp = (VkMemSpan){&fresh, 0};
    vk_mem_use(&sp);
    if (sp.buffer != 77 || use_locks != 1 || stripe_locks != 1 || create_calls != 1) return 4;
    return 0;
}
"""


def test_vk_mem_use_refused_and_striped_sync_fast_paths(tmp_path: Path) -> None:
    cuts = {
        "use.inc": srccut.between(SOURCE, "#define SYNC_STRIPES", "static PlatMutex use_lock")
        + srccut.function(SOURCE, "static void mirror_sync_locked(")
        + srccut.function(SOURCE, "void vk_mem_use(")
        + srccut.function(SOURCE, "void vk_mem_pick(")
    }
    exe = srccut.build(tmp_path, USE_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))
    assert out(exe) == []
