// MKW_CODE_LOCK (default 1; 0 off): the game's code is read when the game starts and stays in RAM, as does what is used
// of the runtime, the GPU driver and the other libraries (plat_code_lock, plat_code_load; Linux). mkwgame.so holds 295
// MiB of code and constants, a file mapping: a guest thread that comes to a function for the first time waits for the
// disk, and when memory is short the kernel drops the pages it finds idle and reads them again at their next use. No
// file read is logged for either, and the renderer is idle. On a BC-250 (15 GiB for the CPU and the GPU, a SATA SSD
// without DRAM that at times answers nothing for 0.1-1.5 s), 138 s of driving in a 2-player Knockout Tour read 104 MiB
// of mkwgame.so in 1578 requests; the ones that met such a pause made frames of 98, 183, 240 and 386 ms (22/12/2026).
// Keeping only what had been used (208 MiB) left the first uses: 183 and 240 ms are from such a run.
#include "cfg.h"
#include "gamelib.h"
#include "host.h"
#include "platform/platform.h"

static void load_main(void *arg) {
    (void)arg;
    uint64_t t0 = plat_now_ms(), game = plat_code_load(rt_game());
    uint64_t t1 = plat_now_ms(), own = plat_code_load((const void *)(uintptr_t)code_lock_start);
    rt_log("boot: the game's code loaded: %.0f MiB in %llu ms, the runtime's %.0f MiB in %llu ms", (double)game / 1048576,
           (unsigned long long)(t1 - t0), (double)own / 1048576, (unsigned long long)(plat_now_ms() - t1));
}

void code_lock_start(void) {
    char why[160];
    if (!cfg_bool("MKW_CODE_LOCK")) return;
    uint64_t bytes = plat_code_lock(why, sizeof why);
    rt_log("boot: code kept in RAM once used: %.0f MiB of address space%s%s (MKW_CODE_LOCK)", (double)bytes / 1048576,
           *why ? "; " : "", why);
    // refused: loaded pages would be dropped like any other. A thread of its own: the game loads meanwhile.
    if (bytes && !*why && !plat_thread_spawn(load_main, NULL, "code load", 0)) rt_log("boot: no thread to load the code");
}
