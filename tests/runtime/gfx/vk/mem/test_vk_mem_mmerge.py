"""The ranges a submission's GPU work writes into a pool's mirror (runtime/gfx/vk/mem/vk_mem_mmerge.c mmerge_note), cut
from the source with the base chunks stood in, both with the sorted jobs (MKW_MMERGE_SORTED, default) and the chain:

- each note becomes jobs for the bytes no earlier job of the submission covers, so the jobs of a pool are disjoint and
  cover exactly the bytes noted, clamped to the pool (90dffe3a, #735: the write-back merged by jobs, which must not
  write a byte twice nor take a base over bytes an earlier part wrote); a repeated range adds nothing.
- a pool larger than the merge's range limit is copied whole (no base), counted as a fallback.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_mmerge.py
"""

from __future__ import annotations

import os
from pathlib import Path
import random

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_mmerge.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXP 512
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static PlatMutex mm_lock;
static int mm_sh_locks, mm_ex_locks;
static void plat_mutex_lock(PlatMutex *m) { (void)m; mm_ex_locks++; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; mm_sh_locks++; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *m) { puts(m); exit(3); }
static uint64_t vk_exec_recording_fence(void) { return 1; }
static uint64_t vk_exec_op_pos(void) { return 1; }
static void vk_mem_grow(void **p, int *cap, size_t sz) { *cap = *cap ? *cap * 2 : 8; *p = realloc(*p, (size_t)*cap * sz); }
static int rt_knob(const char *name, const char *def) {
    const char *e = getenv("MKW_MMERGE_SORTED");
    (void)name;
    return atoi(e && *e ? e : def);
}
#define RT_KNOB_ON(m) ((m) == 1)

typedef struct PoolRec { uint64_t import_lo, import_hi; uint32_t mm_sub; int mm_head, mm_hit, mm_idx; } PoolRec;
typedef struct { uint32_t src, dst, w0, pc; } MCopy;
typedef struct { PoolRec **pools; int np, cpools; MCopy *bp; uint32_t *bwords; int nbp, cbp, cbw; uint32_t id; } MSub;
static MSub *cur;
static volatile int32_t npending;
static uint32_t sub_id = 1;
static int sorted_mode = -1, sorted_now, *srt, nsrt, csrt;
static uint64_t *gap_lo, *gap_hi;
static int cgap;
static uint64_t max_range = 1u << 20, s_base_bytes, s_fallback, s_notes;
static uint64_t base_used;
static int arena_alloc(MSub *s, int kind, uint64_t size, uint64_t align, uint64_t *off) {   // one endless base chunk
    (void)s, (void)kind, (void)align;
    *off = base_used, base_used += size;
    return 0;
}

#include "mmerge.inc"

int main(int argc, char **argv) {   // POOL_SIZE LO:HI...: notes into one pool; prints its jobs and the fallbacks
    static PoolRec r;
    r.import_lo = 0x100000, r.import_hi = r.import_lo + strtoull(argv[1], NULL, 0);
    for (int i = 2; i < argc; i++) {
        unsigned long long lo, hi;
        sscanf(argv[i], "%llu:%llu", &lo, &hi);
        mmerge_note(&r, lo, hi - lo);
    }
    for (int j = 0; j < njobs; j++) printf("%llu %llu %d\n", (unsigned long long)jobs[j].lo, (unsigned long long)jobs[j].hi, jobs[j].ci);
    printf("fallback %llu locks %d %d\n", (unsigned long long)s_fallback, mm_sh_locks, mm_ex_locks);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "typedef struct { PoolRec *r; uint64_t lo, hi, boff;", "int mmerge_mode = -1;")
    cut += "static MJob *jobs;\nstatic int njobs, cjobs;\n"
    for head in ("static void job_add(", "static void gap_push(", "static void note_sorted(", "void mmerge_note("):
        cut += srccut.function(SOURCE, head)
    return srccut.build(tmp_path_factory.mktemp("mmerge"), HARNESS, {"mmerge.inc": cut})


def jobs_of(exe: Path, size: int, notes: list[tuple[int, int]], sorted_: str) -> tuple[list[tuple[int, ...]], int]:
    env = {**os.environ, "MKW_MMERGE_SORTED": sorted_}
    r = srccut.subprocess.run(
        [str(exe), str(size), *(f"{lo}:{hi}" for lo, hi in notes)], env=env, capture_output=True, text=True, timeout=30
    )
    assert r.returncode == 0, r.stdout + r.stderr
    *rows, last = r.stdout.splitlines()
    return [tuple(int(v) for v in row.split()) for row in rows], int(last.split()[1])


def covered(ranges: list[tuple[int, int]]) -> set[int]:
    return {b for lo, hi in ranges for b in range(lo, hi)}


CASES = [
    [(0, 64), (0, 64), (16, 32)],  # repeats: one job
    [(32, 64), (0, 128)],  # around an earlier job: the gaps on both sides
    [(0, 16), (32, 48), (64, 80), (8, 72)],  # across several jobs
    [(4000, 5000)],  # past the pool's end: clamped
    *(
        [(lo := rnd.randrange(0, 4000), lo + rnd.randrange(1, 300)) for _ in range(25)]
        for rnd in [random.Random(s) for s in range(8)]
    ),
]


@pytest.mark.parametrize("sorted_", ["1", "0"])
@pytest.mark.parametrize("notes", CASES)
def test_the_jobs_cover_each_noted_byte_once(exe: Path, sorted_: str, notes: list[tuple[int, int]]) -> None:
    size = 4096
    jobs, fallback = jobs_of(exe, size, notes, sorted_)
    want = covered([(lo, min(hi, size)) for lo, hi in notes])
    got = [b for lo, hi, _ in jobs for b in range(lo, hi)]
    assert len(got) == len(set(got)), jobs  # disjoint (90dffe3a, #735)
    assert set(got) == want
    assert fallback == 0 and all(ci == 0 for *_, ci in jobs)  # each with its base


def test_a_pool_past_the_range_limit_is_copied_whole(exe: Path) -> None:
    jobs, fallback = jobs_of(exe, 2 << 20, [(0, 64)], "1")
    assert jobs == [(0, 64, -1)] and fallback == 1


def test_covered_notes_use_shared_lock_only(exe: Path) -> None:
    # Two disjoint jobs added (2 exclusive locks), then repeated and cross-job covered notes take only shared locks
    env = {**os.environ, "MKW_MMERGE_SORTED": "1"}
    r = srccut.subprocess.run(
        [str(exe), "4096", "0:64", "64:128", "0:64", "16:48", "32:96", "64:128"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    last = r.stdout.splitlines()[-1].split()
    assert int(last[3]) == 6  # all 6 notes checked shared first
    assert int(last[4]) == 2  # only the 2 new ranges took exclusive mm_lock
