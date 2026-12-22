// Which of the game's ASTC textures hold no alpha below 1: those are re-encoded as BC1, half of BC7 (vk_tex_image.c).
// Every block of the storage is looked at when the image is made, on the thread that makes it and the texture workers
// (tex_par.c); the textures a batch of first uses is about to make are scanned together (tex_alpha_ahead_*).
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

// Blocks [at, end) of the storage: -1 when one has alpha below 255 (or *stop is set: another range found one), else 1
// when any block was not padding, 0 otherwise. From each block's endpoints (tex_astc.c astc_block_alpha_one), and not
// even those for a colour endpoint mode without alpha: decoding every texel took 5.4 s of the load on the replay thread
// (bca2). A mode with alpha may still hold alpha 1 everywhere: 728 of 768 ASTC images of the race stayed BC7 for their
// modes (bc1r), 552 of them decode to alpha 1 (bca1). The storage is block-linear, but every 16 bytes is one block.
// Blocks of zeros are layout padding between rows and levels; storage of only zeros is not loaded yet, not opaque.
// Khronos Data Format Specification 1.3, ASTC section (block mode, CEM).
#define ASTC_ALPHA_CEM (1u << 4 | 1u << 5 | 1u << 10 | 1u << 12 | 1u << 13 | 1u << 14 | 1u << 15)
static int alpha_one_range(const uint8_t *p, uint64_t at, uint64_t end, int bw, int bh, volatile int32_t *stop) {
    int any = 0;
    for (uint32_t i = 0; at + 16 <= end; at += 16, i++) {
        if (!(i & 255) && __atomic_load_n(stop, __ATOMIC_RELAXED)) return -1;
        uint64_t lo, hi;
        memcpy(&lo, p + at, 8), memcpy(&hi, p + at + 8, 8);
        if (!lo && !hi) continue;
        any = 1;
        if ((lo & 0x1ff) != 0x1fc && (lo & 0x7ff)) {   // not a void extent, not reserved
            unsigned parts = (unsigned)((lo >> 11) & 3) + 1, cem = 16;
            if (parts == 1) cem = (unsigned)((lo >> 13) & 15);
            else if (((lo >> 23) & 3) == 0) cem = (unsigned)((lo >> 25) & 15);   // several partitions of one class
            if (cem < 16 && !(ASTC_ALPHA_CEM >> cem & 1)) continue;
        }
        if (!astc_block_alpha_one(p + at, (uint32_t)bw, (uint32_t)bh)) return -1;
    }
    return any;
}

// The storage in ALPHA_CHUNK pieces: the scan was ~66 ms of the course load's 1.5 s peak on the replay thread (tl-fp1,
// 16/11/2026). The answer is the serial one: alpha 1 when no piece finds a block below it, any block not padding counted
// over all of them. Replays of four captures (MKW_TEX_PAR=0 against 1, 17/11/2026, the same BC1 count and images): 21 ->
// 8-9 ms (gp397), 19 -> 9 (tt8), 16 -> 8 (title), 11 -> 6 (photo). Pieces of 64 KiB and at least 4 of them left most
// images on the caller (gp397 21 -> 9-11 ms): at 8x8 blocks a 1024x1024 image is 256 KiB.
#define ALPHA_CHUNK (16u << 10)
typedef struct {
    const uint8_t *p;
    uint64_t size;
    int bw, bh;
    uint32_t first, n;             // its pieces; first: in the job of several textures
    volatile int32_t stop, any;
} AlphaJob;

static AlphaJob job_of(const uint8_t *p, uint64_t size, int bw, int bh) {
    AlphaJob J = {p, size & ~15ull, bw, bh, 0, 0, 0, 0};
    J.n = (uint32_t)((J.size + ALPHA_CHUNK - 1) / ALPHA_CHUNK);   // storage is far under 64 TiB
    return J;
}

static void alpha_one_item(void *ctx, uint32_t i) {
    AlphaJob *J = ctx;
    uint64_t at = (uint64_t)i * ALPHA_CHUNK, end = at + ALPHA_CHUNK < J->size ? at + ALPHA_CHUNK : J->size;
    int r = alpha_one_range(J->p, at, end, J->bw, J->bh, &J->stop);
    if (r < 0) __atomic_store_n(&J->stop, 1, __ATOMIC_RELAXED);
    else if (r) __atomic_store_n(&J->any, 1, __ATOMIC_RELAXED);
}

// The textures of a batch of first uses, in one job. One job each woke every worker for each: 9-17 ms of a frame's 140-530
// new textures on the replay thread (BC-250, 2-player Knockout Tour, 22/12/2026). The answers serve tex_bc1_ok on this
// thread until _end; a texture not found there is scanned on its own.
typedef struct { AlphaJob *j; int n, cap, at; uint32_t items; } Ahead;
static _Thread_local Ahead A;

static void ahead_item(void *ctx, uint32_t i) {
    const Ahead *a = ctx;
    int lo = 0, hi = a->n - 1;   // the last texture whose first piece is at most i
    while (lo < hi) {
        int mid = (lo + hi + 1) / 2;
        if (a->j[mid].first <= i) lo = mid; else hi = mid - 1;
    }
    alpha_one_item(&a->j[lo], i - a->j[lo].first);
}

static int same_job(const AlphaJob *a, const AlphaJob *b) {
    return a->p == b->p && a->size == b->size && a->bw == b->bw && a->bh == b->bh;
}

static int alpha_one(const uint8_t *p, uint64_t size, int bw, int bh) {
    AlphaJob J = job_of(p, size, bw, bh);
    for (int k = 0, i = A.at; k < A.n; k++, i = i + 1 == A.n ? 0 : i + 1) {   // asked for in the order they were added
        const AlphaJob *q = &A.j[i];
        if (!same_job(q, &J)) continue;
        A.at = i + 1 == A.n ? 0 : i + 1;
        return !q->stop && q->any;
    }
    int r = alpha_one_range(p, 0, J.size < ALPHA_CHUNK ? J.size : ALPHA_CHUNK, bw, bh, &J.stop);
    if (r < 0 || J.n < 2) return r > 0;   // alpha at its start: the workers are not woken for the rest
    tex_par_for(J.n, alpha_one_item, &J);
    return !J.stop && J.any;
}

// Only storage the CPU can read (the scan), under 4096 texels a side (the 8192x8192 ASTC textures are copy sources of
// the sparse arrays, which must stay BC7 to match them: vk_exec_xfer.c).
enum { BC1, TOO_LARGE, NO_STORAGE, GPU_ONLY, SPARSE, ALPHA, REASONS };
static int stays_bc7(const nvn_texdesc *d, const void *mem, uint64_t addr) {
    return d->width >= 4096 || d->height >= 4096 ? TOO_LARGE : !mem ? NO_STORAGE : nvn_gpu_only(addr) ? GPU_ONLY
           : d->flags & NVN_TEXTURE_FLAGS_SPARSE ? SPARSE : BC1;
}

// MKW_ASTC_BC1 (default 1; 0 keeps BC7). On by default since 08/11/2026: the GPU the same on the 660M with 230-285 MiB
// less of textures (lb0a-lb1b), the 1920x1080 scene 17.6-18.3 -> 15.7 ms on a GTX 1050 Ti (wbc*, wms*), the image 0.0039
// -> 0.0063 from the game's (bca5), no GPU fault at the default 768 MiB of tiles. run-race41 hung the GPU with it and
// MKW_SPARSE_MIB=1024 (31/10/2026). Before it, run-race11 held 1 136 MiB of BC7 in a 3 GB heap and the race's targets
// did not fit.
static int bc1_on(void) {
    static int on = -1;
    if (on < 0) on = !cfg_get("MKW_ASTC_BC1") || !*cfg_get("MKW_ASTC_BC1") || atoi(cfg_get("MKW_ASTC_BC1"));
    return on;
}

int tex_bc1_ok(const tex_t *t, uint64_t addr, const TexVkFormat *f) {
    if (!bc1_on()) return 0;
    static volatile int32_t why[REASONS];   // why an image stays BC7, counted (bc1-t, 08/11/2026)
    static volatile int64_t scan_ns;        // on the threads that make images
    uint64_t ta = tt_begin(), t0 = plat_now_ns();
    int w = stays_bc7(&t->d, t->mem, addr);
    if (!w && !alpha_one(t->mem, t->L.size, f->astc_bw, f->astc_bh)) w = ALPHA;
    tt_end(TT_ALPHA, ta);
    __atomic_add_fetch(&scan_ns, (int64_t)(plat_now_ns() - t0), __ATOMIC_RELAXED);
    plat_inc32(&why[w]);
    int32_t all = 0;
    for (int i = 0; i < REASONS; i++) all += why[i];
    if (all % 4096 == 0)
        rt_log("vk: ASTC BC1 (MKW_ASTC_BC1): %d of %d images; BC7 for 4096+ %d, no CPU storage %d, GPU-only %d, sparse %d, "
               "alpha %d (%.0f ms scanning)", why[BC1], all, why[TOO_LARGE], why[NO_STORAGE], why[GPU_ONLY], why[SPARSE],
               why[ALPHA], scan_ns / 1e6);
    return !w;
}

void tex_alpha_ahead_add(const tex_t *t) {
    TexVkFormat f;
    if (!bc1_on() || !t->mem || !tex_vk_format(t->d.format, &f) || !f.astc_bc7 ||
        (uint64_t)t->d.width * t->d.height < BC7_MIN_TEXELS || stays_bc7(&t->d, t->mem, (uint64_t)(uintptr_t)t->mem))
        return;
    AlphaJob J = job_of(t->mem, t->L.size, f.astc_bw, f.astc_bh);
    for (int i = 0; i < A.n; i++)
        if (same_job(&A.j[i], &J)) return;   // several slots name one texture
    if (A.n == A.cap) {
        A.cap = A.cap ? A.cap * 2 : 256;
        if (!(A.j = realloc(A.j, sizeof *A.j * (size_t)A.cap))) rt_fatal("vk: out of memory (alpha scan)");
    }
    J.first = A.items;
    A.items += J.n;
    A.j[A.n++] = J;
}

void tex_alpha_ahead_run(void) {
    if (!A.n) return;
    uint64_t ta = tt_begin();
    A.at = 0;
    tex_par_for(A.items, ahead_item, &A);
    tt_end(TT_ALPHA, ta);
}

void tex_alpha_ahead_end(void) { A.n = 0, A.items = 0; }
