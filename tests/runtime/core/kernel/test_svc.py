"""The SVC hot path and per-thread SVC counter (runtime/core/kernel/svc.c rt_svc, rt_stats), cut from the source:

- rt_svc checks kern_preempt_pending(c->thread) inline before calling kern_checkpoint, so unpreempted threads skip the
  call.
- per-thread svcs are summed across live threads (g_all), exited threads (g_svcs_exited), and threadless calls
  (g_svcs_orphan) in rt_stats.

Usage: uv run pytest tests/runtime/core/kernel/test_svc.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/kernel/svc.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

typedef struct RtThread {
    int preempt;
    int host_depth;
    uint64_t svcs;
    struct RtThread *all;
} RtThread;

typedef struct { void *thread; } Cpu;
typedef struct { uint64_t svcs, threads, host_calls; } RtStats;

static RtThread *g_all;
static uint64_t g_created = 2, g_svcs_exited = 10;
static uint64_t g_svcs_orphan;
static int kern_host_track = 1;
static int checkpoints, host_lefts, body_calls;

static void lock(void) {}
static void unlock(void) {}
static uint64_t hostfn_calls(void) { return 7; }
static int kern_preempt_pending(const void *t) { return ((const RtThread *)t)->preempt; }
static int *kern_host_depth(void *t) { return &((RtThread *)t)->host_depth; }
static void kern_checkpoint(void) { checkpoints++; }
static void kern_host_left(void *t) { (void)t; host_lefts++; }

static void svc_body(Cpu *c, uint32_t imm, uint64_t pc) {
    (void)imm; (void)pc;
    if (c->thread) ((RtThread *)c->thread)->svcs++;
    else g_svcs_orphan++;
    body_calls++;
}

#include "svc_cuts.inc"

int main(void) {
    RtThread t1 = {.preempt = 0, .host_depth = 0, .svcs = 0};
    RtThread t2 = {.preempt = 1, .host_depth = 0, .svcs = 0, .all = &t1};
    g_all = &t2;

    // No preempt pending: kern_checkpoint is not called, host_depth returns to 0.
    Cpu c1 = {&t1};
    rt_svc(&c1, 0x10, 0x1000);
    rt_svc(&c1, 0x10, 0x1000);
    assert(checkpoints == 0 && host_lefts == 0 && t1.host_depth == 0 && t1.svcs == 2);

    // Preempt pending: kern_checkpoint and kern_host_left are called.
    Cpu c2 = {&t2};
    rt_svc(&c2, 0x10, 0x1000);
    assert(checkpoints == 1 && host_lefts == 1 && t2.host_depth == 0 && t2.svcs == 1);

    // Threadless call: uses g_svcs_orphan and skips checkpoint / host_depth.
    Cpu c0 = {NULL};
    rt_svc(&c0, 0x10, 0x1000);
    assert(checkpoints == 1 && g_svcs_orphan == 1);

    // rt_stats sums live threads + exited + orphan.
    RtStats st = rt_stats();
    assert(body_calls == 4 && st.svcs == 10 + 2 + 1 + 1 && st.threads == 2 && st.host_calls == 7);

    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = "".join(
        srccut.function(SOURCE, head)
        for head in ("RtStats rt_stats(", "void rt_svc(")
    )
    return srccut.build(tmp_path_factory.mktemp("svc"), HARNESS, {"svc_cuts.inc": cuts}, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_rt_svc_checkpoint_and_per_thread_stats(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
