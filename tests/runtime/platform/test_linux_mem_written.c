// The write watch's answers on Linux (runtime/platform/linux_mem.c, built alone), run by test_linux_mem_written.py with
// MKW_WW_FAST=1 and 0: a resetting scan never misses a written page, reports a page that was never written at most
// once (the fast scan's extra upload), and a read of an unwritten page is no write; a peek never reports a page that
// was never written. Prints "ok" last.
#include <stdio.h>

#include "platform.h"

void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
void alt_stack(void) {}

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL: " __VA_ARGS__); putchar('\n'); } } while (0)

#define PG 0x1000ull
#define BASE 0x5000000000ull
#define NP 512ull

static uint64_t pages[NP];

int main(void) {
    if (!plat_mem_reserve(BASE, NP * PG, 1) || !plat_mem_commit(BASE, NP * PG)) {
        puts("no reservation here");
        return 1;
    }
    if (plat_mem_written(BASE, PG, pages, 1, 0) == UINT64_MAX) {
        puts("skip: no write watch on this kernel");
        puts("ok");
        return 0;
    }
    volatile uint8_t *b = (volatile uint8_t *)(uintptr_t)BASE;
    CHECK(plat_mem_written(BASE, NP * PG, pages, NP, 0) == 0, "a peek reports a page never written");
    uint64_t first = plat_mem_written(BASE, NP * PG, pages, NP, 1);
    CHECK(first <= NP, "the first reset reports %llu pages", (unsigned long long)first);
    CHECK(plat_mem_written(BASE, NP * PG, pages, NP, 1) == 0, "a page never written is reported twice");
    for (uint64_t i = 0; i < NP; i += 3) (void)b[i * PG];   // reads: the zero page, no write
    CHECK(plat_mem_written(BASE, NP * PG, pages, NP, 1) == 0, "a read counts as a write");
    for (uint64_t i = 0; i < NP; i += 7) b[i * PG + 5] = 1;
    uint64_t n = plat_mem_written(BASE, NP * PG, pages, NP, 0), want = (NP + 6) / 7;
    CHECK(n == want, "a peek reports %llu written pages of %llu", (unsigned long long)n, (unsigned long long)want);
    n = plat_mem_written(BASE, NP * PG, pages, NP, 1);
    CHECK(n == want, "a reset reports %llu written pages of %llu", (unsigned long long)n, (unsigned long long)want);
    for (uint64_t i = 0; i < n && i < want; i++)
        CHECK(pages[i] == BASE + i * 7 * PG, "written page %llu at %#llx", (unsigned long long)i,
              (unsigned long long)pages[i]);
    CHECK(plat_mem_written(BASE, NP * PG, pages, NP, 1) == 0, "a reset leaves written pages behind");
    b[(NP - 1) * PG] = 2;   // the same page written again after its reset
    n = plat_mem_written(BASE, NP * PG, pages, NP, 1);
    CHECK(n == 1 && pages[0] == BASE + (NP - 1) * PG, "a page written again after a reset is missed");
    puts(failures ? "failed" : "ok");
    return failures != 0;
}
