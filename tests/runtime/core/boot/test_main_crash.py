"""The crash report of runtime/core/boot/main.c (crash_handler), cut from the real source:

- a second thread that faults while the first one's report is being written waits for it: the report comes out whole
  and names the second fault in a "meanwhile" line, and the process ends from the first thread (#1224: the second
  fault ended the process at once and left only the FATAL line);
- a fault inside the report on the reporting thread ends it with one line that says so;
- the lifted function of an address is the nearest function start below it, found without allocating.

Usage: uv run pytest tests/runtime/core/boot/test_main_crash.py
"""

from __future__ import annotations

import os
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/main.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
static void sleep_ms(unsigned ms) { Sleep(ms); }
static uint32_t tid(void) { return (uint32_t)GetCurrentThreadId(); }
typedef HANDLE th_t;
static DWORD WINAPI th_entry(void *a) { ((void (*)(void))a)(); return 0; }
static void th_start(th_t *t, void (*fn)(void)) { *t = CreateThread(NULL, 0, th_entry, (void *)fn, 0, NULL); }
#else
#include <pthread.h>
#include <time.h>
#include <unistd.h>
static void sleep_ms(unsigned ms) { struct timespec ts = {ms / 1000, (long)(ms % 1000) * 1000000}; nanosleep(&ts, NULL); }
static uint32_t tid(void) { return (uint32_t)(uintptr_t)pthread_self(); }
typedef pthread_t th_t;
static void *th_entry(void *a) { ((void (*)(void))a)(); return NULL; }
static void th_start(th_t *t, void (*fn)(void)) { pthread_create(t, NULL, th_entry, (void *)fn); }
#endif

#define MAX_MODULES 4
typedef struct { uint64_t count; void *const *fns; const uint64_t *addrs; } RtModule;
typedef struct { uint64_t x[31], sp, pc; } Cpu;
typedef struct {
    const char *what;
    uint32_t code;
    uintptr_t rip, offset;
    int access;
    uint64_t addr;
    const char *module;
    uintptr_t ret;
    char thread[32], host_stack[64];
} PlatCrash;

static void *fns[3] = {(void *)0x1000, (void *)0x3000, (void *)0x2000};
static const uint64_t addrs[3] = {0x71000, 0x73000, 0x72000};
static int mallocs;
int rt_linked_modules(RtModule *m, int max) { (void)max; m[0] = (RtModule){3, fns, addrs}; return 1; }
static const char *ldr_describe(uint64_t a, char *d, size_t n) { snprintf(d, n, "main+%#llx", (unsigned long long)a); return d; }
static void rt_logf(const char *f, ...) { va_list ap; va_start(ap, f); vprintf(f, ap); va_end(ap); fflush(stdout); }
static void rt_log_raw(const char *s, size_t n) { fwrite(s, 1, n, stdout); fflush(stdout); }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { return __atomic_exchange_n(p, v, __ATOMIC_SEQ_CST); }
static uint32_t plat_thread_id(void) { return tid(); }
static void plat_sleep_ms(uint32_t ms) { sleep_ms(ms); }
static int plat_mem_readable(uint64_t a, uint64_t n) { (void)a, (void)n; return 0; }
static uint64_t LD64(uint64_t a) { (void)a; return 0; }
static uint32_t first_tid;
static void plat_exit(int code) { printf("exit %d from %s\n", code, tid() == first_tid ? "first" : "second"); fflush(stdout); _exit(0); }

static volatile int second_in, nest;
static void crash_handler(const PlatCrash *x);
static Cpu *kern_cpu(void);
#define malloc(n) (mallocs++, malloc(n))
#include "crash.inc"
#undef malloc

static PlatCrash fault(const char *what, uintptr_t rip) {
    PlatCrash c = {.what = what, .code = 0xc0000005, .rip = rip, .offset = rip, .access = 0, .addr = 0x198, .module = "mkwgame"};
    return c;
}
// the first thread's report reaches the guest registers only after the second thread has faulted (or, with nest, it
// faults itself there)
static Cpu *kern_cpu(void) {
    if (nest) { PlatCrash c = fault("access violation", 0x2abc); crash_handler(&c); }
    while (!second_in) sleep_ms(1);
    sleep_ms(100);
    return NULL;
}
static void first(void) { first_tid = tid(); PlatCrash c = fault("access violation", 0x2abc); crash_handler(&c); }
static void second(void) { while (!first_tid) sleep_ms(1); sleep_ms(20); second_in = 1; PlatCrash c = fault("illegal instruction", 0x3010); crash_handler(&c); }

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "lookup")) {
        printf("%llx %llx %llx %d\n", (unsigned long long)lifted_function(0x2abc), (unsigned long long)lifted_function(0x3010),
               (unsigned long long)lifted_function(0x800), mallocs);
        return 0;
    }
    nest = argc > 1 && !strcmp(argv[1], "nest");
    th_t a, b;
    th_start(&a, first);
    if (!nest) th_start(&b, second);
    for (;;) sleep_ms(1000);
}
"""


def build(tmp: Path) -> Path:
    cut = srccut.between(SOURCE, "// ---- crash reporter", "// ---- self-test")
    flags = ("-std=gnu11", "-Wall", "-Wno-unused-function") + (() if os.name == "nt" else ("-pthread",))
    return srccut.build(tmp, HARNESS, {"crash.inc": cut}, flags=flags)


def test_second_fault_waits_for_the_whole_report(tmp_path: Path) -> None:
    out = srccut.run(build(tmp_path)).stdout
    assert "FATAL: access violation" in out
    assert "not on a guest thread" in out, out  # the report went on past the second fault
    assert "meanwhile 1 other thread faulted, the first: thread" in out
    assert "illegal instruction at mkwgame+0x3010" in out
    assert out.rstrip().endswith("exit 71 from first"), out


def test_fault_inside_the_report_says_so(tmp_path: Path) -> None:
    out = srccut.run(build(tmp_path), "nest").stdout
    assert "(the crash report faulted itself: access violation at host" in out
    assert "exit 71 from first" in out


def test_lifted_function_nearest_below_without_allocating(tmp_path: Path) -> None:
    out = srccut.run(build(tmp_path), "lookup").stdout.split()
    assert out == ["72000", "73000", "0", "0"]
