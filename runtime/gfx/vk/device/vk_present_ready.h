// MKW_PRESENT_READY (vk_backend.c): when an immediate present goes out. With an immediate present a picture reaches the
// screen when the GPU executes the present, so one made at the pacer's slot while the GPU is still on the frame shows
// it at the GPU's varying end, not on the slot grid. The present thread then waits for the frame's blit and presents
// at the latest of the slot, the GPU's end and the previous present plus the slot interval less 1/16 of it: a late
// frame does not leave the next one a short interval, and the shown times come back to the grid by 1/16 of an
// interval a frame (a whole interval, as totk-pc-recomp does, kept the delay of one late frame on every later one).
// Idea from totk-pc-recomp 953dc94 (MIT, TOTK_PRESENT_READY: shown intervals spread 1.49 -> 0.11 ms at an 80 fps limit
// on an RX 9070). Header only, so the rule is tested alone (tests/runtime/gfx/vk/device/test_vk_present_ready.py).
#pragma once

#include <stdint.h>

#define PRESENT_READY_CATCHUP 16          // a held present comes 1/16 of the interval early: the way back to the grid
#define PRESENT_READY_MAX_NS 100000000ull // intervals over 100 ms (loads, menus' hitches) hold nothing

// at: the frame's slot; done: when the GPU finished its blit; last: the previous present's time (0: none);
// interval: this slot less the previous one. Returns the time to present at.
static inline uint64_t present_ready_at(uint64_t at, uint64_t done, uint64_t last, uint64_t interval) {
    uint64_t t = done > at ? done : at;
    if (last && interval && interval <= PRESENT_READY_MAX_NS) {
        uint64_t min = last + interval - interval / PRESENT_READY_CATCHUP;
        if (t < min) t = min;
    }
    return t;
}
