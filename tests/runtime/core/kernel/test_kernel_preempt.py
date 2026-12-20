"""Priority inheritance fast path (runtime/core/kernel/kernel_preempt.c eff_prio) and W_LOCK waiter counting
(runtime/core/kernel/kernel.c), cut from the real sources:

- when g_wait_locks == 0, eff_prio returns the owner's raw priority in O(1) without scanning g_wait.
- when a higher-priority thread blocks on a guest mutex owned by a lower-priority thread (via wait_enqueue or
  lock_acquire_for), g_wait_locks becomes non-zero and eff_prio returns the waiter's priority.
- waking or timing out the W_LOCK waiter returns g_wait_locks to 0 and restores raw priority.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_preempt.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
PREEMPT_SRC = ROOT / "runtime/core/kernel/kernel_preempt.c"
KERNEL_SRC = ROOT / "runtime/core/kernel/kernel.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#define WAITERS_BIT 0x40000000u
#define R_TIMEOUT 0xEA01u
#define RT_TRACE_SCHED 64u
enum { W_NONE, W_LOCK, W_CONDVAR, W_ADDRESS, W_SYNC };
enum { S_LOCK = 7, CRIT_WAKE = 1 };

typedef struct RtThread {
    int prio;
    uint32_t handle;
    int wkind, woke;
    uint64_t waddr, wkey, wobj, wseq;
    uint32_t wtag, wres, waker;
    uint64_t wake_at;
    struct RtThread *next;
    int cv;
} RtThread;

static RtThread *g_wait, *tcur;
static int g_wait_locks;
static uint64_t g_wseq;
static unsigned rt_trace;
static int g_crit_on;

static uint64_t kern_now_ns(void) { return 0; }
static void crit_add(int k, uint32_t a, uint32_t b, int st, uint64_t obj, uint64_t ts) {
    (void)k; (void)a; (void)b; (void)st; (void)obj; (void)ts;
}
static void simtrace(const char *t, uint32_t a, uint32_t b, uint32_t c) { (void)t; (void)a; (void)b; (void)c; }
static void plat_cond_signal(int *cv) { (*cv)++; }
static void acct(RtThread *t, int st) { (void)t; (void)st; }
static uint32_t ld32(uint64_t a) { return *(volatile uint32_t *)(uintptr_t)a; }
static int cas32(uint64_t a, uint32_t *exp, uint32_t v) {
    uint32_t *p = (uint32_t *)(uintptr_t)a;
    if (*p != *exp) { *exp = *p; return 0; }
    *p = v;
    return 1;
}

#include "kernel_cuts.inc"
#include "eff_prio.inc"

int main(void) {
    uint32_t mutex = 0x1001u | WAITERS_BIT;
    RtThread owner = {.prio = 44, .handle = 0x1001u};
    RtThread waiter = {.prio = 30, .handle = 0x1002u, .waddr = (uint64_t)(uintptr_t)&mutex};
    RtThread cv_waiter = {.prio = 28, .handle = 0x1003u, .waddr = (uint64_t)(uintptr_t)&mutex};

    // No W_LOCK waiters: eff_prio skips g_wait completely (even if g_wait has a sentinel non-NULL pointer).
    g_wait = (RtThread *)(uintptr_t)0xdeadbeefull;
    assert(g_wait_locks == 0);
    assert(eff_prio(&owner) == 44);
    g_wait = NULL;

    // Enqueue a W_LOCK waiter: g_wait_locks increments and eff_prio inherits priority 30.
    wait_enqueue(&g_wait, &waiter, W_LOCK, ++g_wseq);
    assert(g_wait_locks == 1);
    assert(eff_prio(&owner) == 30);

    // Enqueue a W_CONDVAR waiter: g_wait_locks stays 1, eff_prio stays 30.
    wait_enqueue(&g_wait, &cv_waiter, W_CONDVAR, ++g_wseq);
    assert(g_wait_locks == 1);
    assert(eff_prio(&owner) == 30);

    // Convert W_CONDVAR waiter into W_LOCK via lock_acquire_for: g_wait_locks becomes 2, eff_prio inherits 28.
    lock_acquire_for(&cv_waiter, (uint64_t)(uintptr_t)&mutex, 0x1003u);
    assert(g_wait_locks == 2);
    assert(eff_prio(&owner) == 28);

    // Wake cv_waiter: g_wait_locks drops to 1, eff_prio falls back to 30.
    wake(&cv_waiter, 0);
    assert(g_wait_locks == 1);
    assert(eff_prio(&owner) == 30);

    // Wake waiter: g_wait_locks drops to 0, eff_prio returns to raw 44.
    wake(&waiter, 0);
    assert(g_wait_locks == 0);
    assert(eff_prio(&owner) == 44);

    // lock_acquire_for when mutex is free wakes the condvar waiter directly without changing g_wait_locks.
    mutex = 0;
    wait_enqueue(&g_wait, &cv_waiter, W_CONDVAR, ++g_wseq);
    lock_acquire_for(&cv_waiter, (uint64_t)(uintptr_t)&mutex, 0x1003u);
    assert(g_wait_locks == 0 && mutex == 0x1003u && cv_waiter.wkind == W_NONE);

    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    kernel_cuts = "".join(
        srccut.function(KERNEL_SRC, head)
        for head in (
            "static void wait_unlink(",
            "void wake_in(",
            "void wake(",
            "static void wait_enqueue(",
            "void lock_acquire_for(",
        )
    )
    eff = srccut.function(PREEMPT_SRC, "static int eff_prio(")
    cuts = {"kernel_cuts.inc": kernel_cuts, "eff_prio.inc": eff}
    return srccut.build(tmp_path_factory.mktemp("kernel_preempt"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_eff_prio_and_wait_locks_accounting(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
