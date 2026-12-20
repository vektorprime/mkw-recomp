// MKW_REPLAY_SPIKE_MS=<ms> (diagnosis): what a slow replay item, submission or RomFS open spent its time on. Each
// thread keeps sums of the calls that can stall it (vkAllocateMemory, vkQueueSubmit2, vkQueueBindSparse, the VRAM
// pressure pass, the write-back order wait, the perf_end kinds) next to process-wide ones; a snapshot adds the thread's
// CPU and run-queue time (/proc/thread-self/schedstat) and its faults and context switches (getrusage). The difference
// of two snapshots around a slow item splits its wall time into on-CPU, waiting for a core and blocked, and names the
// calls it was blocked in. Lines carry t= (CLOCK_MONOTONIC ms, the clock of MKW_FRAMES' host_ms) to line them up with
// the frame rows and an outside sampler.
// Why: 2P Knockout Tour frames over 100 ms (7 a run, 20/12/2026) are mostly the replay taking 80-560 ms for one item,
// with texture uploads and pipelines near 0; the existing spike line gave the item and no reason.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"

#ifdef __linux__
#include <fcntl.h>
#include <pthread.h>
#include <sys/resource.h>
#include <unistd.h>
#endif

int spike_live;
_Thread_local uint64_t spike_tl[SPK_N];
uint64_t spike_all[SPK_N];
volatile uint64_t spike_frame;

uint64_t spike_limit_ns(void) {
    static int state;
    static uint64_t ns;
    if (!__atomic_load_n(&state, __ATOMIC_ACQUIRE)) {
        const char *v = cfg_get("MKW_REPLAY_SPIKE_MS");
        ns = v && *v ? strtoull(v, NULL, 10) * 1000000ull : 0;
        __atomic_store_n(&spike_live, ns != 0, __ATOMIC_RELAXED);
        __atomic_store_n(&state, 1, __ATOMIC_RELEASE);
    }
    return ns;
}

void spike_snap(SpikeSnap *s) {
    memset(s, 0, sizeof *s);
    s->wall = plat_now_ns();
    memcpy(s->tl, spike_tl, sizeof s->tl);
    for (int i = 0; i < SPK_N; i++) s->all[i] = __atomic_load_n(&spike_all[i], __ATOMIC_RELAXED);
#ifdef __linux__
    static _Thread_local int fd = -2;
    if (fd == -2) fd = open("/proc/thread-self/schedstat", O_RDONLY | O_CLOEXEC);
    char b[96];
    ssize_t n = fd >= 0 ? pread(fd, b, sizeof b - 1, 0) : -1;
    if (n > 0) {
        b[n] = 0;
        unsigned long long cpu = 0, rq = 0;
        if (sscanf(b, "%llu %llu", &cpu, &rq) == 2) s->cpu = cpu, s->rq = rq;
    }
    struct rusage ru;
    if (!getrusage(RUSAGE_THREAD, &ru))
        s->majflt = ru.ru_majflt, s->minflt = ru.ru_minflt, s->vcs = ru.ru_nvcsw, s->ivcs = ru.ru_nivcsw;
#endif
}

// "cpu A rq B blocked C ms, faults major M minor N, switches V+I; alloc ... ms (n, MiB) ...; all threads: ..."
int spike_fmt(const SpikeSnap *a, const SpikeSnap *b, char *buf, int cap) {
    static const char *const name[SPK_N] = {"alloc", "", "", "queue submit", "sparse bind", "pressure", "wb order",
                                            "pacing", "fence", "drain", "pipeline", "texture", "astc"};
    double wall = (b->wall - a->wall) / 1e6, cpu = (b->cpu - a->cpu) / 1e6, rq = (b->rq - a->rq) / 1e6;
    int k = snprintf(buf, (size_t)cap, "t=%.1f cpu %.1f rq %.1f blocked %.1f ms, faults major %ld minor %ld, switches %ld+%ld;",
                     b->wall / 1e6, cpu, rq, wall - cpu - rq, b->majflt - a->majflt, b->minflt - a->minflt,
                     b->vcs - a->vcs, b->ivcs - a->ivcs);
    for (int pass = 0; pass < 2 && k < cap; pass++) {
        const uint64_t *x = pass ? a->all : a->tl, *y = pass ? b->all : b->tl;
        k += snprintf(buf + k, (size_t)(cap - k), pass ? " all threads:" : " this thread:");
        int any = 0;
        for (int i = 0; i < SPK_N && k < cap; i++) {
            if (i == SPK_ALLOC_N || i == SPK_ALLOC_B) continue;
            uint64_t d = y[i] - x[i];
            if (d < 500000) continue;   // under 0.5 ms
            any = 1;
            if (i == SPK_ALLOC)
                k += snprintf(buf + k, (size_t)(cap - k), " alloc %.1f ms (%llu, %.0f MiB)", d / 1e6,
                              (unsigned long long)(y[SPK_ALLOC_N] - x[SPK_ALLOC_N]),
                              (y[SPK_ALLOC_B] - x[SPK_ALLOC_B]) / 1048576.0);
            else
                k += snprintf(buf + k, (size_t)(cap - k), " %s %.1f", name[i], d / 1e6);
        }
        if (!any && k < cap) k += snprintf(buf + k, (size_t)(cap - k), " -");
    }
    return k < cap ? k : cap - 1;
}

// A thread's name for the log lines ("" where there is none).
void spike_thread_name(char *out, int cap) {
    out[0] = 0;
#ifdef __linux__
    pthread_getname_np(pthread_self(), out, (size_t)cap);
#endif
}

// A present (perf_present, the render thread): with the interval at the limit or more, the guest main thread's share
// of it on the CPU, waiting for a core and blocked, and its major faults (/proc/self/task/<tid>/schedstat and stat).
// The main thread runs the game's frame; blocked there with the replay idle is a stall on the game's side.
void spike_present(uint64_t frame, uint64_t d, uint32_t main_tid) {
    uint64_t lim = spike_limit_ns();
    __atomic_store_n(&spike_frame, frame, __ATOMIC_RELAXED);
    if (!lim || !main_tid) return;
#ifdef __linux__
    static uint32_t tid;
    static int fs = -1, ft = -1;
    static uint64_t cpu0, rq0;
    static long maj0, min0;
    if (tid != main_tid) {
        char p[64];
        if (fs >= 0) close(fs), close(ft);
        snprintf(p, sizeof p, "/proc/self/task/%u/schedstat", main_tid);
        fs = open(p, O_RDONLY | O_CLOEXEC);
        snprintf(p, sizeof p, "/proc/self/task/%u/stat", main_tid);
        ft = open(p, O_RDONLY | O_CLOEXEC);
        tid = main_tid, cpu0 = rq0 = 0, maj0 = min0 = 0;
    }
    char b[640];
    unsigned long long cpu = 0, rq = 0;
    long mn = 0, mj = 0;
    char st = '?';
    ssize_t n = fs >= 0 ? pread(fs, b, sizeof b - 1, 0) : -1;
    if (n > 0) b[n] = 0, sscanf(b, "%llu %llu", &cpu, &rq);
    n = ft >= 0 ? pread(ft, b, sizeof b - 1, 0) : -1;
    if (n > 0) {
        b[n] = 0;
        char *e = strrchr(b, ')');   // after the name: state ppid pgrp session tty tpgid flags minflt cminflt majflt
        unsigned long long fl, cmn;
        int x;
        if (e) sscanf(e + 2, "%c %d %d %d %d %d %llu %ld %llu %ld", &st, &x, &x, &x, &x, &x, &fl, &mn, &cmn, &mj);
    }
    if (cpu0 && d >= lim) {
        double dc = (cpu - cpu0) / 1e6, dr = (rq - rq0) / 1e6;
        rt_log("perf: frame spike %llu: t=%.1f interval %.1f ms; guest main thread cpu %.1f rq %.1f blocked %.1f ms, "
               "faults major %ld minor %ld, state now %c", (unsigned long long)frame, plat_now_ns() / 1e6, d / 1e6, dc,
               dr, d / 1e6 - dc - dr, mj - maj0, mn - min0, st);
    }
    cpu0 = cpu, rq0 = rq, maj0 = mj, min0 = mn;
#else
    (void)d;
#endif
}

// /proc/vmstat's reclaim and compaction counters (system-wide), for the slow vkAllocateMemory line: a difference across
// one call says whether the kernel reclaimed (and through zswap) or compacted memory for it.
static const char *const vm_name[SPV_N] = {"allocstall_normal", "allocstall_movable", "pgscan_direct", "pgsteal_direct",
                                           "compact_stall", "compact_migrate_scanned", "compact_free_scanned",
                                           "pgmigrate_success", "zswpout", "pswpout", "compact_fail"};
void spike_vmstat(uint64_t v[SPV_N]) {
    memset(v, 0, sizeof(uint64_t) * SPV_N);
#ifdef __linux__
    int fd = open("/proc/vmstat", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return;
    static _Thread_local char b[16384];
    ssize_t n = read(fd, b, sizeof b - 1);
    close(fd);
    if (n <= 0) return;
    b[n] = 0;
    for (char *p = b; p && *p;) {
        char *nl = strchr(p, '\n');
        char *sp = strchr(p, ' ');
        if (sp && (!nl || sp < nl))
            for (int i = 0; i < SPV_N; i++) {
                size_t L = strlen(vm_name[i]);
                if ((size_t)(sp - p) == L && !memcmp(p, vm_name[i], L)) v[i] = strtoull(sp + 1, NULL, 10);
            }
        p = nl ? nl + 1 : NULL;
    }
#endif
}

int spike_vmstat_fmt(const uint64_t a[SPV_N], const uint64_t b[SPV_N], char *buf, int cap) {
    return snprintf(buf, (size_t)cap, "direct reclaim stalls %llu, scanned %llu stolen %llu pages; compaction stalls %llu "
                    "(failed %llu), scanned %llu migrate + %llu free, migrated %llu pages; zswap out %llu, disk swap out %llu",
                    (unsigned long long)(b[0] + b[1] - a[0] - a[1]), (unsigned long long)(b[2] - a[2]),
                    (unsigned long long)(b[3] - a[3]), (unsigned long long)(b[4] - a[4]),
                    (unsigned long long)(b[10] - a[10]), (unsigned long long)(b[5] - a[5]),
                    (unsigned long long)(b[6] - a[6]), (unsigned long long)(b[7] - a[7]),
                    (unsigned long long)(b[8] - a[8]), (unsigned long long)(b[9] - a[9]));
}
