// Adapted from mkw-neo dm/host/hle_touch.c @ 0ace41d42 (MIT, Copyright (c) 2026 seedds): the finger table and its
// short-press latch.
// The touch screen as nn::hid's TouchScreenState (input_touch.h). MKW reads it once a frame (main+0x25e473c, a sead
// touch device) and looks only at state 0: whether any finger is down and the x, y of the last one, in panel pixels of
// 1920x1080 (input_touch.h); a read whose sampling number did not advance counts as no finger. Its touch controller turns that into
// the controller's pointer (main+0x25e6224) and main+0xd1ebc copies it into the game's per-player input.
// The latch: the game sees only the newest state, so a finger put down and lifted between two reads would be lost. Each
// finger is first reported once with Start, and released only after one more report with End once lifted (down and up
// between two reads: Start in this report, End in the next).
// TouchState (0x28 bytes, libnx HidTouchState): +0 delta time (ns), +8 attributes (bit 0 Start, bit 1 End), +0xc
// finger id, +0x10 x, +0x14 y, +0x18 / +0x1c diameter x / y, +0x20 rotation angle. TouchScreenState<16>: +0 sampling
// number, +8 touch count, the TouchStates from +0x10.
#include <string.h>

#include "host.h"
#include "input_touch.h"
#include "platform/platform.h"

enum { F_EMPTY, F_DOWN, F_LIFTED };
// again, ax, ay: the same slot pressed again before its End went out (the next read reports End, then the new Start)
typedef struct {
    int st, reported, again;
    float x, y, ax, ay;
} Finger;
static Finger fing[TOUCH_FINGERS];
static struct {
    int used;
    uint64_t id;
} owner[TOUCH_FINGERS];   // which window finger holds each slot (the slot is the finger id the game sees)
static PlatMutex lock = PLAT_MUTEX_INIT;
static int64_t sample;
static uint64_t last_ns;

static int slot_of(uint64_t id) {
    for (int s = 0; s < TOUCH_FINGERS; s++)
        if (owner[s].used && owner[s].id == id) return s;
    return -1;
}

// A free slot, one whose last finger has been reported lifted first (a slot still waiting for its End takes the
// re-press path)
static int slot_new(uint64_t id) {
    int s = -1;
    for (int i = 0; i < TOUCH_FINGERS && s < 0; i++)
        if (!owner[i].used && fing[i].st == F_EMPTY) s = i;
    for (int i = 0; i < TOUCH_FINGERS && s < 0; i++)
        if (!owner[i].used) s = i;
    if (s >= 0) owner[s].used = 1, owner[s].id = id;
    return s;
}

static void lift(int s) {
    owner[s].used = 0;
    if (fing[s].st == F_DOWN) fing[s].st = F_LIFTED;
    fing[s].again = 0;   // pressed again and lifted again before End went out: the re-press is dropped
}

void input_touch_event(uint64_t finger, int down, float px, float py) {
    plat_mutex_lock(&lock);
    int s = slot_of(finger);
    if (!down) {
        if (s >= 0) lift(s);
    } else if (s >= 0 || (s = slot_new(finger)) >= 0) {
        Finger *f = &fing[s];
        if (f->st == F_LIFTED && f->reported) {
            f->again = 1, f->ax = px, f->ay = py;
        } else {
            if (f->st == F_EMPTY) f->reported = 0;
            f->st = F_DOWN;   // (lifted, not reported yet: as if held all along)
            f->x = px, f->y = py;
        }
    }
    plat_mutex_unlock(&lock);
}

void input_touch_lift_all(void) {
    plat_mutex_lock(&lock);
    for (int s = 0; s < TOUCH_FINGERS; s++)
        if (owner[s].used) lift(s);
    plat_mutex_unlock(&lock);
}

int input_touch_panel(float nx, float ny, const float pic[4], float *px, float *py) {
    if (pic[2] <= 0 || pic[3] <= 0) return 0;
    float u = (nx - pic[0]) / pic[2], v = (ny - pic[1]) / pic[3];
    if (u < 0 || u >= 1 || v < 0 || v >= 1) return 0;
    *px = u * TOUCH_PANEL_W, *py = v * TOUCH_PANEL_H;
    return 1;
}

static int32_t clamp_px(float v, int32_t hi) {
    int32_t i = (int32_t)v;
    return i < 0 ? 0 : i > hi ? hi : i;
}

void input_touch_fill(uint8_t *out, uint64_t now_ns) {
    memset(out, 0, TOUCH_STATE_SIZE);
    plat_mutex_lock(&lock);
    int64_t samp = ++sample, dt = last_ns ? (int64_t)(now_ns - last_ns) : 0;
    last_ns = now_ns;
    int32_t k = 0;
    for (int s = 0; s < TOUCH_FINGERS; s++) {
        Finger *f = &fing[s];
        if (f->st == F_EMPTY) continue;
        uint32_t attr = 0;
        if (!f->reported) attr = 1, f->reported = 1;   // Start: its first report
        else if (f->st == F_LIFTED) attr = 2;           // End: Start went out before, lifted since
        uint8_t *t = out + 0x10 + 0x28 * k++;
        int32_t x = clamp_px(f->x, TOUCH_PANEL_W - 1), y = clamp_px(f->y, TOUCH_PANEL_H - 1), d = 30, id = s;
        memcpy(t + 0x00, &dt, 8);
        memcpy(t + 0x08, &attr, 4);
        memcpy(t + 0x0c, &id, 4);
        memcpy(t + 0x10, &x, 4);
        memcpy(t + 0x14, &y, 4);
        memcpy(t + 0x18, &d, 4);
        memcpy(t + 0x1c, &d, 4);
        if (attr & 2) {   // End reported: free it, or start the re-press that came in the meantime
            if (f->again) *f = (Finger){.st = F_DOWN, .x = f->ax, .y = f->ay};
            else f->st = F_EMPTY;
        }
    }
    plat_mutex_unlock(&lock);
    memcpy(out, &samp, 8);
    memcpy(out + 8, &k, 4);
    static int told;   // once: a player's log shows the touch screen reached the game
    if (k && !told++) {
        int32_t x, y;
        memcpy(&x, out + 0x10 + 0x10, 4);
        memcpy(&y, out + 0x10 + 0x14, 4);
        rt_log("touch: the game read its first touch, at %d,%d of the 1920x1080 panel (sample %lld)", x, y, (long long)samp);
    }
}
