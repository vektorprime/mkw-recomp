"""The texture worker pool of runtime/gfx/nvn/tex/tex_par.c (tex_par_for, tex_par_threads, MKW_TEX_PAR), cut from the
real source and run on real threads (pthreads, or Win32's on Windows):

- the pool is the hardware threads minus 2 (the replay and the main guest thread), 1 to 8 with the caller; MKW_TEX_PAR=0
  starts no worker.
- every item of a job runs exactly once and the caller returns after the last, over thousands of jobs in a row (each
  worker joins each generation once: a worker that joined twice would leave the caller waiting).
- an item that calls tex_par_for, a second caller while the pool is busy and a thread marked solo run their items on
  their own thread instead of waiting on the pool (a nested job would otherwise deadlock).
- the second caller shares what is left of its job once the pool is free: it ran all of it alone (26-47 ms of alpha
  scan on the replay thread with every worker idle, 22/12/2026).

Usage: uv run pytest tests/runtime/gfx/nvn/tex/test_tex_par.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/tex/tex_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
typedef SRWLOCK PlatMutex;
typedef CONDITION_VARIABLE PlatCond;
#define PLAT_MUTEX_INIT SRWLOCK_INIT
#define PLAT_COND_INIT CONDITION_VARIABLE_INIT
static void plat_mutex_lock(PlatMutex *m) { AcquireSRWLockExclusive(m); }
static void plat_mutex_unlock(PlatMutex *m) { ReleaseSRWLockExclusive(m); }
static int plat_mutex_trylock(PlatMutex *m) { return TryAcquireSRWLockExclusive(m) != 0; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { SleepConditionVariableSRW(c, m, INFINITE, 0); }
static void plat_cond_broadcast(PlatCond *c) { WakeAllConditionVariable(c); }
typedef struct { void (*fn)(void *); void *arg; } Start;
static DWORD WINAPI start(LPVOID p) { Start s = *(Start *)p; free(p); s.fn(s.arg); return 0; }
static int spawn(void (*fn)(void *), void *arg) {
    Start *s = malloc(sizeof *s);
    s->fn = fn, s->arg = arg;
    HANDLE h = CreateThread(NULL, 0, start, s, 0, NULL);
    if (!h) return 0;
    CloseHandle(h);
    return 1;
}
static uintptr_t self_id(void) { return (uintptr_t)GetCurrentThreadId(); }
#else
#include <pthread.h>
typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
static void plat_mutex_lock(PlatMutex *m) { pthread_mutex_lock(m); }
static void plat_mutex_unlock(PlatMutex *m) { pthread_mutex_unlock(m); }
static int plat_mutex_trylock(PlatMutex *m) { return pthread_mutex_trylock(m) == 0; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { pthread_cond_wait(c, m); }
static void plat_cond_broadcast(PlatCond *c) { pthread_cond_broadcast(c); }
typedef struct { void (*fn)(void *); void *arg; } Start;
static void *start(void *p) { Start s = *(Start *)p; free(p); s.fn(s.arg); return NULL; }
static int spawn(void (*fn)(void *), void *arg) {
    Start *s = malloc(sizeof *s);
    s->fn = fn, s->arg = arg;
    pthread_t t;
    if (pthread_create(&t, NULL, start, s)) return 0;
    pthread_detach(t);
    return 1;
}
static uintptr_t self_id(void) { return (uintptr_t)pthread_self(); }
#endif

typedef struct { volatile int32_t state; } PlatOnce;
#define PLAT_ONCE_INIT {0}
static PlatMutex once_lock = PLAT_MUTEX_INIT;
static void plat_once(PlatOnce *o, void (*fn)(void *), void *arg) {
    plat_mutex_lock(&once_lock);
    if (!o->state) fn(arg), o->state = 1;
    plat_mutex_unlock(&once_lock);
}
static int32_t plat_xadd32(volatile int32_t *p, int32_t v) { return __atomic_fetch_add(p, v, __ATOMIC_SEQ_CST); }
static int spawned;
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)name, (void)stack;
    return spawn(fn, arg) ? ++spawned : 0;
}
static uint32_t cpus;
static uint32_t plat_cpu_count(void) { return cpus; }
static void plat_thread_background(void) {}
static const char *knob = "1";
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return atoi(knob); }
static void rt_log(const char *fmt, ...) { (void)fmt; }
typedef void TexParFn(void *ctx, uint32_t i);

#include "par.inc"

#define ITEMS 64
static volatile int32_t hits[ITEMS], inner_hits;
static uintptr_t caller;
static volatile int32_t off_caller;   // items some other thread ran

static void item(void *ctx, uint32_t i) {
    (void)ctx;
    plat_xadd32(&hits[i], 1);
    if (self_id() != caller) plat_xadd32(&off_caller, 1);
}

static void inner(void *ctx, uint32_t i) { (void)ctx, (void)i; plat_xadd32(&inner_hits, 1); }
static void nesting(void *ctx, uint32_t i) {
    item(ctx, i);
    tex_par_for(5, inner, NULL);
}

static int check(uint32_t n, int32_t want) {
    for (uint32_t i = 0; i < ITEMS; i++)
        if (hits[i] != (i < n ? want : 0)) return printf("item %u ran %d times, not %d\n", i, hits[i], want), 0;
    return 1;
}

// a second caller's jobs, run while the main thread's are on the pool
static volatile int32_t other_done;
static int32_t other_hits[8];
static void other_item(void *ctx, uint32_t i) { (void)ctx; plat_xadd32(&other_hits[i], 1); }
static void other(void *arg) {
    (void)arg;
    for (int j = 0; j < 2000; j++) tex_par_for(8, other_item, NULL);
    plat_xadd32(&other_done, 1);
}

// a job that came in while the pool was busy for a moment: its first item lets the other caller's job end
static volatile int32_t held, let_go;
static void hold_item(void *ctx, uint32_t i) {
    (void)ctx, (void)i;
    plat_xadd32(&held, 1);
    while (!let_go) {}
}
static void holder(void *arg) {
    (void)arg;
    tex_par_for(2, hold_item, NULL);
    plat_xadd32(&other_done, 1);
}
static void late_item(void *ctx, uint32_t i) {
    item(ctx, i);
    if (!i)
        for (let_go = 1; !other_done;) {}
    for (volatile int k = 0; k < 200000; k++) {}   // long enough for the workers to come
}

int main(int argc, char **argv) {
    cpus = (uint32_t)atoi(argv[2]);
    if (argc > 3) knob = argv[3];
    caller = self_id();
    if (!strcmp(argv[1], "threads")) {
        int n = tex_par_threads();
        printf("threads %d spawned %d\n", n, spawned);
    } else if (!strcmp(argv[1], "jobs")) {
        int32_t total = 0;
        for (int j = 0; j < 3000; j++) {
            uint32_t n = (uint32_t)(j % ITEMS) + 1;
            memset((void *)hits, 0, sizeof hits);
            tex_par_for(n, item, NULL);
            if (!check(n, 1)) return 1;
            total += n;
        }
        printf("jobs ok %d items\n", total);
    } else if (!strcmp(argv[1], "nested")) {
        for (int j = 0; j < 500; j++) tex_par_for(16, nesting, NULL);
        if (!check(16, 500)) return 1;
        printf("nested ok inner %d\n", inner_hits);
    } else if (!strcmp(argv[1], "solo")) {
        tex_par_threads();
        tex_par_solo_here();
        tex_par_for(ITEMS, item, NULL);
        if (!check(ITEMS, 1)) return 1;
        printf("solo off caller %d\n", off_caller);
    } else if (!strcmp(argv[1], "two")) {
        tex_par_threads();
        spawn(other, NULL);
        for (int j = 0; j < 2000; j++) tex_par_for(ITEMS, item, NULL);
        while (!other_done) {}
        if (!check(ITEMS, 2000)) return 1;
        for (int i = 0; i < 8; i++)
            if (other_hits[i] != 2000) return printf("other item %d ran %d times\n", i, other_hits[i]), 1;
        printf("two ok\n");
    } else if (!strcmp(argv[1], "late")) {
        spawn(holder, NULL);
        while (!held) {}
        tex_par_for(ITEMS, late_item, NULL);
        if (!check(ITEMS, 1)) return 1;
        printf("late shared %d\n", off_caller > 0);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("#define PAR_MAX_THREADS") :]  # the whole pool, after the includes the harness replaces
    flags = ("-std=gnu11", "-O1") if os.name == "nt" else ("-std=gnu11", "-O1", "-pthread")
    return srccut.build(tmp_path_factory.mktemp("par"), HARNESS, {"par.inc": cut}, flags=flags)


def run(exe: Path, *args: str) -> str:
    """The program's output; a job that never returns is a deadlock (the pool or a nested caller waiting forever)."""
    try:
        r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{args}: hung (a job never returned)")
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize(
    ("cpus", "threads"),
    [(1, 1), (3, 1), (4, 2), (6, 4), (10, 8), (64, 8)],  # minus the replay and the guest thread, at most 8
)
def test_pool_size_follows_the_processors(exe: Path, cpus: int, threads: int) -> None:
    assert run(exe, "threads", str(cpus)) == f"threads {threads} spawned {threads - 1}"


def test_tex_par_0_starts_no_worker(exe: Path) -> None:
    assert run(exe, "threads", "16", "0") == "threads 1 spawned 0"


@pytest.mark.parametrize("cpus", [3, 6, 16])
def test_every_item_runs_once_per_job(exe: Path, cpus: int) -> None:
    assert run(exe, "jobs", str(cpus)) == f"jobs ok {sum(j % 64 + 1 for j in range(3000))} items"


def test_a_nested_job_runs_on_its_caller(exe: Path) -> None:
    assert run(exe, "nested", "16") == f"nested ok inner {500 * 16 * 5}"


def test_a_solo_thread_runs_its_items_itself(exe: Path) -> None:
    assert run(exe, "solo", "16") == "solo off caller 0"


def test_a_second_caller_does_not_wait_on_the_pool(exe: Path) -> None:
    assert run(exe, "two", "16") == "two ok"


def test_a_second_caller_shares_the_rest_once_the_pool_is_free(exe: Path) -> None:
    assert run(exe, "late", "16") == "late shared 1"
