// MKW_GPU_CLOCKS=adaptive (vk_pstate.c): the rule that moves an AMD GPU between its standard and peak stable pstate,
// from how much of the render thread's time goes waiting for the GPU. Idea from Longshot's RX_VK_GPU_CLOCK=adaptive
// (Team MagicBean, GPL-3.0, gpu/vk/gpu_clock.h; no code taken): at the standard pstate, two looks in a row (a look is
// four ticks of half a second, each tick's share counted up to 15 %) above 10 % waiting for the GPU ask for the peak;
// the peak is held 30 s, then the standard is tried again; a try that comes back to the peak within 6 s doubles the
// hold, up to 240 s. After a change the next half second is not looked at (the frames in flight saw the old clock).
// Longshot on a Steam Deck OLED against its standard pstate: 1 % lows +5.1 %, worst frame -13 %. Header only, so the
// rule is tested alone (tests/runtime/gfx/vk/device/test_vk_pstate_adapt.py).
#pragma once

#include <stdint.h>

enum { ADAPT_STANDARD = 1, ADAPT_PEAK = 4 };   // AMDGPU_CTX_STABLE_PSTATE_STANDARD and _PEAK

#define ADAPT_TICK_NS 500000000ll
#define ADAPT_SETTLE_NS 500000000ll
#define ADAPT_LOOK_TICKS 4
#define ADAPT_UP 0.10
#define ADAPT_TICK_CAP 0.15
#define ADAPT_UP_LOOKS 2
#define ADAPT_HOLD_NS 30000000000ll
#define ADAPT_HOLD_MAX_NS 240000000000ll
#define ADAPT_TRY_NS 6000000000ll

typedef struct {
    int state;               // ADAPT_STANDARD or ADAPT_PEAK
    int64_t since;           // when state began
    int64_t settle_until;    // ticks before this are dropped
    int64_t hold;            // how long the peak is held before the standard is tried again
    int trying;              // the standard now is a try after a hold at the peak
    int ups;                 // looks in a row above ADAPT_UP
    int look_n;              // ticks in the current look
    double look_sum, share;  // their capped shares; the last look's share (for the log)
} PstateAdapt;

static inline void pstate_adapt_init(PstateAdapt *a, int64_t now) {
    *a = (PstateAdapt){.state = ADAPT_STANDARD, .since = now, .settle_until = now + ADAPT_SETTLE_NS,
                       .hold = ADAPT_HOLD_NS};
}

static inline void pstate_adapt_change(PstateAdapt *a, int state, int64_t now) {
    a->state = state, a->since = now, a->settle_until = now + ADAPT_SETTLE_NS;
    a->ups = 0, a->look_n = 0, a->look_sum = 0;
}

// One tick at now, share the part of the tick the render thread spent waiting for the GPU (0..1). Returns the pstate
// to hold from now on.
static inline int pstate_adapt_tick(PstateAdapt *a, int64_t now, double share) {
    if (now < a->settle_until) return a->state;
    if (a->state == ADAPT_PEAK) {
        if (now - a->since >= a->hold) {
            pstate_adapt_change(a, ADAPT_STANDARD, now);
            a->trying = 1;
        }
        return a->state;
    }
    a->look_sum += share < 0 ? 0 : share > ADAPT_TICK_CAP ? ADAPT_TICK_CAP : share;
    if (++a->look_n < ADAPT_LOOK_TICKS) return a->state;
    a->share = a->look_sum / a->look_n;
    a->look_n = 0, a->look_sum = 0;
    a->ups = a->share > ADAPT_UP + 1e-9 ? a->ups + 1 : 0;
    if (a->ups >= ADAPT_UP_LOOKS) {
        int back = a->trying && now - a->since <= ADAPT_TRY_NS;
        a->hold = back ? (a->hold * 2 < ADAPT_HOLD_MAX_NS ? a->hold * 2 : ADAPT_HOLD_MAX_NS) : ADAPT_HOLD_NS;
        a->trying = 0;
        pstate_adapt_change(a, ADAPT_PEAK, now);
    } else if (a->trying && now - a->since > ADAPT_TRY_NS) {
        a->trying = 0;   // the try held: the next peak starts from the shortest hold
    }
    return a->state;
}
