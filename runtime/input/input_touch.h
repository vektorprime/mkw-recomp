// The touch screen as the game reads it (input_touch.c): the window's fingers (input_sdl.c) in, nn::hid's
// TouchScreenState out (sdk/ov/ov_touch.c).
#pragma once
#include <stdint.h>

// The panel is the Switch 2's 1920x1080 screen: the photo mode's stickers (1.7.0+) take the touch in pixels of 1080p
// (a 1280x720 tap at 320,590 picked the sticker at ~197,370); sead's 1280x720 pointer is not what they read.
enum { TOUCH_PANEL_W = 1920, TOUCH_PANEL_H = 1080, TOUCH_FINGERS = 16 };

// Window thread. A finger (any 64-bit id: SDL's, or TOUCH_MOUSE_FINGER for the mouse) put down or moved (down 1) or
// lifted (down 0), at panel pixels px, py (input_touch_panel).
#define TOUCH_MOUSE_FINGER UINT64_MAX
void input_touch_event(uint64_t finger, int down, float px, float py);
// Every finger lifted (the window lost the focus, the menu opened): each one still reports its End once.
void input_touch_lift_all(void);
// A point of the window, normalized (0..1, from the top left), to panel pixels, given the rectangle the picture fills in
// it (pic: x, y, w, h, normalized; gfx_picture_rect). Returns 0 for a point outside the picture.
int input_touch_panel(float nx, float ny, const float pic[4], float *px, float *py);
// Game thread: the newest sample as one TouchScreenState<16> (0x10 + 16 * 0x28 bytes) at out.
#define TOUCH_STATE_SIZE (0x10 + TOUCH_FINGERS * 0x28)
void input_touch_fill(uint8_t *out, uint64_t now_ns);
