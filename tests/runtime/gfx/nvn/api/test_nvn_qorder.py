"""The queue event ordering of runtime/gfx/nvn/api/nvn_qorder.c, cut from the real source:

- mode(): on by default (7cee2258, #430: in submit order a split-screen race drew every view with the last view's
  culling); MKW_QUEUE_WAITS=0 is a census only, "ab" in the B blocks, "auto" with multiple views; read once.
- piece and FeSlot pooling under qo, inline ev_inline[8] vs >8 heap spill, O(1) ev_find in nvn_event_cpu_signal
  (never inserts untracked events), RT_TRACE_PERF gating of kern_now_ns(), episode-closing *fe == NULL fast path,
  and cross-queue ordering correctness.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_qorder.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/api/nvn_qorder.c"
KNOB = ROOT / "runtime/core/diag/perf.c"

MODE_HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *cfg_get(const char *k) { return getenv(k); }
static void rt_log(const char *f, ...) { (void)f; }

#include "mode.inc"

int main(void) {
    int a = mode();
    setenv("MKW_QUEUE_WAITS", "0", 1);   // read once: a later change does not count
    int b = mode();
    printf("%d %d\n", a, b);
    return 0;
}
"""

QORDER_HARNESS = r"""
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int held; uint64_t locks; } PlatMutex;
#define PLAT_MUTEX_INIT {0, 0}
static void plat_mutex_lock(PlatMutex *m) { m->held++; m->locks++; }
static void plat_mutex_unlock(PlatMutex *m) { m->held--; }

enum { RT_TRACE_PERF = 32 };
static unsigned rt_trace;
static uint64_t now_ns_val = 1000, now_ns_calls;
static uint64_t kern_now_ns(void) { now_ns_calls++; return now_ns_val += 100; }

static const char *cfg_get(const char *k) { return getenv(k); }
static int rt_knob(const char *name, const char *def) { (void)name; (void)def; return 1; }
#define RT_KNOB_ON(m) ((m) == 2 ? 0 : (m) == 3 ? 1 : (m))
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    vfprintf(stderr, f, ap);
    fprintf(stderr, "\n");
    va_end(ap);
    exit(3);
}

static struct { uint64_t frames; } gfx_counters;
static uint64_t gfx_frame_next(void) { return gfx_counters.frames + 1; }

enum {
    OP_END = 0,
    OP_BEGIN = 2,
    OP_SIGNAL_EVENT = 4,
    OP_DRAW = 25,
    OP_WAIT_EVENT = 50,
    OP_QUEUE = 51,
};

enum {
    NVN_EVENT_SIGNAL_MODE_WRITE = 0,
    NVN_EVENT_SIGNAL_MODE_ADD = 1,
    NVN_EVENT_WAIT_MODE_EQUAL = 0,
    NVN_EVENT_WAIT_MODE_GEQUAL_WRAP = 1,
};

typedef struct { uint32_t op, size; } op_hdr;
typedef struct { uint64_t queue; } p_queue;
typedef struct { volatile uint32_t *val; uint32_t mode, value; } p_signal_event;
typedef struct { volatile uint32_t *val; uint32_t mode, value; } p_wait_event;
typedef struct { uint32_t tag, pad; } p_draw;

static inline const void *nvn_op_payload(const op_hdr *h) { return h + 1; }
static inline const op_hdr *nvn_op_first(uint64_t handle) { return (const op_hdr *)(uintptr_t)handle; }
static inline const op_hdr *nvn_op_next(const op_hdr *h) { return (const op_hdr *)((const uint8_t *)h + h->size); }

// Each test recording has a 16-byte header holding its total size right before the handle pointer.
typedef struct { size_t size; size_t pad; } RecPrefix;
static size_t nvn_copy_size(uint64_t handle) { return ((const RecPrefix *)(uintptr_t)handle - 1)->size; }

#define NVN_SUB_EVOPS 256
static const uint8_t *nvn_sub_evop[NVN_SUB_EVOPS];
static int nvn_sub_nevop;
static uint64_t nvn_sub_events, nvn_sub_waits;

static uint8_t *nvn_stream_alloc(size_t n) {
    RecPrefix *pf = malloc(sizeof *pf + n + 16);
    if (!pf) exit(4);
    pf->size = n + 16;
    return (uint8_t *)(pf + 1) + 8;
}

static uint64_t nvn_stream_commit(uint8_t *ops, size_t n) {
    uint8_t *p = ops - 8;
    op_hdr b = {OP_BEGIN, 8}, e = {OP_END, 8};
    memcpy(p, &b, sizeof b);
    memcpy(ops + n, &e, sizeof e);
    return (uint64_t)(uintptr_t)p;
}

typedef struct { void *slot; uint64_t h; int n; } FillRec;
static FillRec fills[64];
static int nfills;
static void fake_held_fill(void *slot, const uint64_t *handles, int n) {
    fills[nfills++] = (FillRec){slot, n ? handles[0] : 0, n};
}

typedef struct { void (*held_fill)(void *slot, const uint64_t *handles, int n); } GfxBackend;
static GfxBackend fake_be = {fake_held_fill};
static GfxBackend *gfx_backend(void) { return &fake_be; }

#include "qorder.inc"

// Helpers to build test recordings with RecPrefix + OP_BEGIN + ops + OP_END.
typedef struct { uint8_t *buf; size_t len, cap; } RecBuf;
static RecBuf rec_begin(void) {
    RecBuf r = {malloc(4096), sizeof(RecPrefix), 4096};
    op_hdr b = {OP_BEGIN, 8};
    memcpy(r.buf + r.len, &b, sizeof b);
    r.len += sizeof b;
    return r;
}
static const uint8_t *rec_emit(RecBuf *r, uint32_t op, const void *payload, size_t psz) {
    size_t sz = sizeof(op_hdr) + psz;
    if (r->len + sz + 16 > r->cap) { r->cap *= 2; r->buf = realloc(r->buf, r->cap); }
    uint8_t *dst = r->buf + r->len;
    op_hdr h = {op, (uint32_t)sz};
    memcpy(dst, &h, sizeof h);
    if (psz) memcpy(dst + sizeof h, payload, psz);
    r->len += sz;
    return dst;
}
static uint64_t rec_end(RecBuf *r) {
    op_hdr e = {OP_END, 8};
    memcpy(r->buf + r->len, &e, sizeof e);
    r->len += sizeof e;
    ((RecPrefix *)r->buf)->size = r->len - sizeof(RecPrefix);
    return (uint64_t)(uintptr_t)(r->buf + sizeof(RecPrefix));
}
static void rec_free(uint64_t h) { free((RecPrefix *)(uintptr_t)h - 1); }

static void prep_sub(const uint64_t *hs, int n) {
    nvn_sub_nevop = 0;
    nvn_sub_events = nvn_sub_waits = 0;
    for (int i = 0; i < n; i++) {
        Span s = handle_ops(hs[i]);
        for (const uint8_t *p = s.p; p < s.end; p += op_at(p)->size) {
            uint32_t op = op_at(p)->op;
            if (op == OP_SIGNAL_EVENT) { nvn_sub_events++; nvn_sub_evop[nvn_sub_nevop++] = p; }
            else if (op == OP_WAIT_EVENT) { nvn_sub_waits++; nvn_sub_evop[nvn_sub_nevop++] = p; }
        }
    }
}

static void check(int cond, const char *msg) {
    if (!cond) { fprintf(stderr, "FAIL: %s\n", msg); exit(1); }
}

static void test_piece_ev_inline_and_overflow(void) {
    uint8_t fake_ops[256];
    const uint8_t *p = fake_ops, *end = fake_ops + sizeof fake_ops;

    // 0 events in range
    nvn_sub_nevop = 0;
    Piece *pc0 = piece_new(p, end);
    check(pc0->nev == 0 && pc0->ev == NULL, "0 events -> ev NULL");
    piece_free(pc0);

    // 1..8 events in range -> inline array, zero heap alloc
    for (int k = 1; k <= PIECE_EV_INLINE; k++) {
        nvn_sub_nevop = k;
        for (int i = 0; i < k; i++) nvn_sub_evop[i] = p + i * 8;
        Piece *pc = piece_new(p, end);
        check(pc->nev == k, "inline nev");
        check(pc->ev == pc->ev_inline, "inline ev pointer");
        for (int i = 0; i < k; i++) check(pc->ev[i] == p + i * 8, "inline entry match");
        piece_free(pc);
    }

    // >8 events (12) -> heap overflow preserves all 12 in order
    nvn_sub_nevop = 12;
    for (int i = 0; i < 12; i++) nvn_sub_evop[i] = p + i * 8;
    Piece *pc12 = piece_new(p, end);
    check(pc12->nev == 12, "overflow nev");
    check(pc12->ev != pc12->ev_inline && pc12->ev != NULL, "overflow heap buffer");
    for (int i = 0; i < 12; i++) check(pc12->ev[i] == p + i * 8, "overflow entry match");
    piece_free(pc12);

    // nevop == -1 -> fallback walk mode
    nvn_sub_nevop = -1;
    Piece *pc_fb = piece_new(p, end);
    check(pc_fb->nev == -1 && pc_fb->ev == NULL, "fallback nev -1");
    piece_free(pc_fb);
}

static void test_pools_reuse_and_cap(void) {
    uint8_t fake_ops[64];
    nvn_sub_nevop = 0;

    // Drain any existing pool items
    Piece *tmp_p[PIECE_POOL_MAX + 16];
    int n_p = PIECE_POOL_MAX + 10;
    for (int i = 0; i < n_p; i++) tmp_p[i] = piece_new(fake_ops, fake_ops + 64);
    for (int i = 0; i < n_p; i++) piece_free(tmp_p[i]);
    check(piece_pool_n == PIECE_POOL_MAX, "piece pool capped at PIECE_POOL_MAX");

    Piece *a = piece_new(fake_ops, fake_ops + 64);
    piece_free(a);
    Piece *b = piece_new(fake_ops, fake_ops + 64);
    check(a == b, "piece_new reuses freed Piece from pool");
    piece_free(b);

    FeSlot *tmp_s[FESLOT_POOL_MAX + 16];
    int n_s = FESLOT_POOL_MAX + 10;
    for (int i = 0; i < n_s; i++) tmp_s[i] = slot_new();
    for (int i = 0; i < n_s; i++) slot_free(tmp_s[i]);
    check(slot_pool_n == FESLOT_POOL_MAX, "slot pool capped at FESLOT_POOL_MAX");

    FeSlot *s1 = slot_new();
    slot_free(s1);
    FeSlot *s2 = slot_new();
    check(s1 == s2, "slot_new reuses freed FeSlot from pool");
    slot_free(s2);
}

static void test_ordering_and_closing_fast_path(void) {
    const void *qA = (const void *)0x1000, *qB = (const void *)0x2000;
    static volatile uint32_t ev1 = 0;
    nfills = 0;

    // Gate kern_now_ns when RT_TRACE_PERF is off
    rt_trace = 0;
    now_ns_calls = 0;

    // Queue A: draw(1), wait(ev1 >= 1), draw(2)
    RecBuf rA = rec_begin();
    p_draw d1 = {1, 0}, d2 = {2, 0};
    p_wait_event w1 = {&ev1, NVN_EVENT_WAIT_MODE_GEQUAL_WRAP, 1};
    rec_emit(&rA, OP_DRAW, &d1, sizeof d1);
    rec_emit(&rA, OP_WAIT_EVENT, &w1, sizeof w1);
    rec_emit(&rA, OP_DRAW, &d2, sizeof d2);
    uint64_t hA = rec_end(&rA);

    // Queue B: draw(3), signal(ev1 = 1)
    RecBuf rB = rec_begin();
    p_draw d3 = {3, 0};
    p_signal_event sg1 = {&ev1, NVN_EVENT_SIGNAL_MODE_WRITE, 1};
    rec_emit(&rB, OP_DRAW, &d3, sizeof d3);
    rec_emit(&rB, OP_SIGNAL_EVENT, &sg1, sizeof sg1);
    uint64_t hB = rec_end(&rB);

    void *feA = NULL;
    prep_sub(&hA, 1);
    int heldA = nvn_qorder_submit(qA, &hA, 1, &feA);
    check(heldA == 1 && feA != NULL, "A is held with FeSlot");
    nvn_qorder_attach(feA, (void *)0xAA);
    check(nfills == 0, "episode still open before B");

    void *feB = (void *)0xDEAD;
    prep_sub(&hB, 1);
    uint64_t locks_before = qo.locks;
    int heldB = nvn_qorder_submit(qB, &hB, 1, &feB);
    check(heldB == 1 && feB == NULL, "closing submit B returns held=1, fe=NULL");
    check(qo.locks == locks_before + 1, "closing submit takes qo once");
    nvn_qorder_attach(feB, (void *)0xBB);   // NULL attach is a no-op
    check(qo.locks == locks_before + 1, "NULL attach does not lock qo");
    check(nfills == 1 && fills[0].slot == (void *)0xAA && fills[0].n == 1, "slot A filled with stream");
    check(now_ns_calls == 0, "zero kern_now_ns calls when RT_TRACE_PERF is off");

    // Verify exact ordered stream: Q(A), draw(1), Q(B), draw(3), signal(ev1), Q(A), draw(2)
    Span out_s = handle_ops(fills[0].h);
    uint32_t seq_ops[16];
    uint64_t seq_vals[16];
    int seq_n = 0;
    for (const uint8_t *p = out_s.p; p < out_s.end; p += op_at(p)->size) {
        const op_hdr *h = op_at(p);
        seq_ops[seq_n] = h->op;
        if (h->op == OP_QUEUE) seq_vals[seq_n] = ((const p_queue *)nvn_op_payload(h))->queue;
        else if (h->op == OP_DRAW) seq_vals[seq_n] = ((const p_draw *)nvn_op_payload(h))->tag;
        else seq_vals[seq_n] = 0;
        seq_n++;
    }
    check(seq_n == 7, "7 ops in ordered stream");
    check(seq_ops[0] == OP_QUEUE && seq_vals[0] == (uintptr_t)qA, "op 0: Q(A)");
    check(seq_ops[1] == OP_DRAW && seq_vals[1] == 1, "op 1: draw(1)");
    check(seq_ops[2] == OP_QUEUE && seq_vals[2] == (uintptr_t)qB, "op 2: Q(B)");
    check(seq_ops[3] == OP_DRAW && seq_vals[3] == 3, "op 3: draw(3)");
    check(seq_ops[4] == OP_SIGNAL_EVENT, "op 4: signal");
    check(seq_ops[5] == OP_QUEUE && seq_vals[5] == (uintptr_t)qA, "op 5: Q(A)");
    check(seq_ops[6] == OP_DRAW && seq_vals[6] == 2, "op 6: draw(2)");

    rec_free(fills[0].h);
    rec_free(hA);
    rec_free(hB);
}

static void test_perf_trace_enables_timing(void) {
    const void *qA = (const void *)0x1000, *qB = (const void *)0x2000;
    static volatile uint32_t ev2 = 0;
    nfills = 0;
    rt_trace = RT_TRACE_PERF;
    now_ns_calls = 0;
    st_ns = st_close_ns = st_out_ns = 0;

    RecBuf rA = rec_begin();
    p_wait_event w = {&ev2, NVN_EVENT_WAIT_MODE_EQUAL, 1};
    p_draw d = {9, 0};
    rec_emit(&rA, OP_WAIT_EVENT, &w, sizeof w);
    rec_emit(&rA, OP_DRAW, &d, sizeof d);
    uint64_t hA = rec_end(&rA);

    RecBuf rB = rec_begin();
    p_signal_event sg = {&ev2, NVN_EVENT_SIGNAL_MODE_WRITE, 1};
    rec_emit(&rB, OP_SIGNAL_EVENT, &sg, sizeof sg);
    uint64_t hB = rec_end(&rB);

    void *feA = NULL, *feB = NULL;
    prep_sub(&hA, 1);
    check(nvn_qorder_submit(qA, &hA, 1, &feA) == 1 && feA != NULL, "perf A held");
    nvn_qorder_attach(feA, (void *)0x11);
    prep_sub(&hB, 1);
    check(nvn_qorder_submit(qB, &hB, 1, &feB) == 1 && feB == NULL, "perf B closes");
    check(now_ns_calls > 0 && st_ns > 0 && st_close_ns > 0 && st_out_ns > 0, "RT_TRACE_PERF records timing");

    rt_trace = 0;
    rec_free(fills[0].h);
    rec_free(hA);
    rec_free(hB);
}

static void test_cpu_signal_hash_lookup(void) {
    // Signaling > EV_MAX untracked events must never insert into ev[]
    volatile uint32_t untracked[EV_MAX + 32];
    memset((void *)untracked, 0, sizeof untracked);
    int used_before = 0;
    for (int i = 0; i < EV_MAX; i++) used_before += ev[i].val != NULL;
    for (int i = 0; i < EV_MAX + 32; i++) nvn_event_cpu_signal(&untracked[i]);
    int used_after = 0;
    for (int i = 0; i < EV_MAX; i++) used_after += ev[i].val != NULL;
    check(used_after == used_before, "cpu signal of untracked events does not pollute ev[]");

    // Tracked event unblocks a waiting queue via ev_find
    const void *qA = (const void *)0x3000;
    static volatile uint32_t ev_cpu = 0;
    nfills = 0;
    st_cpu = 0;

    RecBuf rA = rec_begin();
    p_wait_event w = {&ev_cpu, NVN_EVENT_WAIT_MODE_GEQUAL_WRAP, 5};
    p_draw d = {42, 0};
    rec_emit(&rA, OP_WAIT_EVENT, &w, sizeof w);
    rec_emit(&rA, OP_DRAW, &d, sizeof d);
    uint64_t hA = rec_end(&rA);

    void *feA = NULL;
    prep_sub(&hA, 1);
    check(nvn_qorder_submit(qA, &hA, 1, &feA) == 1 && feA != NULL, "cpu wait held");
    nvn_qorder_attach(feA, (void *)0xCC);
    check(nfills == 0, "waiting before cpu signal");

    ev_cpu = 5;
    nvn_event_cpu_signal(&ev_cpu);
    check(nfills == 1 && fills[0].slot == (void *)0xCC && fills[0].n == 1, "cpu signal unblocked and filled");
    check(st_cpu == 1, "st_cpu incremented");

    rec_free(fills[0].h);
    rec_free(hA);
}

int main(void) {
    test_piece_ev_inline_and_overflow();
    test_pools_reuse_and_cap();
    test_ordering_and_closing_fast_path();
    test_perf_trace_enables_timing();
    test_cpu_signal_hash_lookup();
    printf("OK\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def mode_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(KNOB, "int rt_knob(") + srccut.function(SOURCE, "static int mode(void)")
    harness = (
        MODE_HARNESS.replace('setenv("MKW_QUEUE_WAITS", "0", 1)', '_putenv("MKW_QUEUE_WAITS=0")')
        if os.name == "nt"
        else MODE_HARNESS
    )
    return srccut.build(tmp_path_factory.mktemp("qorder_mode"), harness, {"mode.inc": cut})


@pytest.fixture(scope="module")
def qorder_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    body = "\n".join(line for line in lines if not line.lstrip().startswith("#include")) + "\n"
    return srccut.build(tmp_path_factory.mktemp("qorder"), QORDER_HARNESS, {"qorder.inc": body})


@pytest.mark.parametrize(("value", "mode"), [(None, 1), ("0", 0), ("1", 1), ("ab", 2), ("auto", 3)])
def test_the_queue_order_mode(mode_exe: Path, monkeypatch: pytest.MonkeyPatch, value: str | None, mode: int) -> None:
    monkeypatch.delenv("MKW_QUEUE_WAITS", raising=False)
    if value is not None:
        monkeypatch.setenv("MKW_QUEUE_WAITS", value)
    r = srccut.run(mode_exe)
    assert r.returncode == 0 and r.stdout.split() == [str(mode), str(mode)], r.stderr  # 7cee2258, #430


def test_qorder_pools_lookup_timing_and_ordering(qorder_exe: Path) -> None:
    r = srccut.run(qorder_exe)
    assert r.returncode == 0 and r.stdout.strip() == "OK", r.stderr
