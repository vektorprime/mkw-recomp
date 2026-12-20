// Function census (MKW_FN_CENSUS=<list>, out to <list>.out): how often each listed function of main runs, and on how
// many frames, so a census of candidate sites (tools/analisis/bin/perstep.py) can tell code that runs once per logic
// step (a call on nearly every frame of a scene) from code that runs on load or on an event (fps-libres: 1 295 frame
// timers and smoothings, which the static call graph cannot place: through vtable slots it reaches all of main).
//
// It rides the function-entry hook of the lifted code (FN_ENTER, g_fnprof), as MKW_IMPORT_CENSUS does. A call counts
// when the callee is in the list (a hash probe after a range check); a frame counts once per function, the first call
// that sees a new frame number swapping it in. The file is rewritten every 600 frames and at exit, so a run cut short
// keeps what it saw.
//
//   <list>      one function per line, main+0xOFF (anything after a tab or space is ignored; # starts a comment)
//   <list>.out  main+0xOFF, calls, frames with a call, first and last such frame, and the run's frames so far
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "cfg.h"
#include "gamelib.h"
#include "host.h"
#include "nvn_api.h"
#include "platform/platform.h"

#define HSIZE 32768   // power of two, at least twice the list (fps-libres lists 7 749 functions)
#define WRITE_EVERY 600

static uint64_t keys[HSIZE];   // function address, 0 = free; filled at init, read-only afterwards
static uint64_t calls[HSIZE], frames_hit[HSIZE], first_frame[HSIZE], last_frame[HSIZE];
static uint64_t lo = UINT64_MAX, hi, main_base, written_at;
static int nkeys;
static char out_path[1024];
volatile int fncensus_on;

static uint32_t h(uint64_t a) { return (uint32_t)((a >> 2) * 0x9E3779B1u) & (HSIZE - 1); }

static int slot_of(uint64_t addr) {
    for (uint32_t i = h(addr), n = 0; n < HSIZE; i = (i + 1) & (HSIZE - 1), n++) {
        if (keys[i] == addr) return (int)i;
        if (!keys[i]) return -1;
    }
    return -1;
}

static void add_key(uint64_t addr) {
    if (slot_of(addr) >= 0) return;
    if (2 * (nkeys + 1) > HSIZE) rt_fatal("fncensus: more than %d functions listed", HSIZE / 2);
    uint32_t i = h(addr);
    while (keys[i]) i = (i + 1) & (HSIZE - 1);
    keys[i] = addr, last_frame[i] = UINT64_MAX, nkeys++;
    if (addr < lo) lo = addr;
    if (addr > hi) hi = addr;
}

void fncensus_init(void) {
    const char *p = cfg_get("MKW_FN_CENSUS");
    if (!p || !*p) return;
    const RtLoaded *m = ldr_module(0);
    if (strcmp(m->name, "main")) rt_fatal("fncensus: module 0 is %s, not main", m->name);
    main_base = m->base;
    FILE *f = fopen(p, "r");
    if (!f) rt_fatal("fncensus: cannot read %s (MKW_FN_CENSUS)", p);
    char line[256];
    while (fgets(line, sizeof line, f)) {
        unsigned long long off;
        if (line[0] != '#' && sscanf(line, "main+%llx", &off) == 1) add_key(main_base + off);
    }
    fclose(f);
    snprintf(out_path, sizeof out_path, "%s.out", p);
    fncensus_on = 1;
    rt_fnprof_set(1);
    rt_log("fncensus: counting calls and frames of %d functions of main (MKW_FN_CENSUS=%s, out %s)", nkeys, p,
           out_path);
}

void fncensus_write(void) {
    if (!fncensus_on) return;
    char tmp[1100];
    snprintf(tmp, sizeof tmp, "%s.tmp", out_path);
    FILE *f = fopen(tmp, "w");
    if (!f) { rt_log("fncensus: cannot write %s", tmp); return; }
    uint64_t frames = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED);
    fprintf(f, "# function\tcalls\tframes_hit\tfirst_frame\tlast_frame\trun_frames (MKW_FN_CENSUS, fncensus.c)\n");
    for (int i = 0; i < HSIZE; i++) {
        if (!keys[i]) continue;
        uint64_t n = __atomic_load_n(&calls[i], __ATOMIC_RELAXED);
        fprintf(f, "main+%#" PRIx64 "\t%" PRIu64 "\t%" PRIu64 "\t%" PRIu64 "\t%" PRIu64 "\t%" PRIu64 "\n",
                keys[i] - main_base, n, __atomic_load_n(&frames_hit[i], __ATOMIC_RELAXED),
                n ? first_frame[i] : 0, n ? __atomic_load_n(&last_frame[i], __ATOMIC_RELAXED) : 0, frames);
    }
    fclose(f);
    if (!plat_file_replace(tmp, out_path)) rt_log("fncensus: cannot replace %s", out_path);
}

void fncensus_hit(uint64_t addr) {
    if (addr - lo > hi - lo) return;
    int i = slot_of(addr);
    if (i < 0) return;
    uint64_t frame = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED);
    if (__atomic_fetch_add(&calls[i], 1, __ATOMIC_RELAXED) == 0) first_frame[i] = frame;
    if (__atomic_exchange_n(&last_frame[i], frame, __ATOMIC_RELAXED) != frame)
        __atomic_fetch_add(&frames_hit[i], 1, __ATOMIC_RELAXED);
    uint64_t w = __atomic_load_n(&written_at, __ATOMIC_RELAXED);
    if (frame >= w + WRITE_EVERY && __atomic_compare_exchange_n(&written_at, &w, frame, 0, __ATOMIC_RELAXED,
                                                                __ATOMIC_RELAXED))
        fncensus_write();
}
