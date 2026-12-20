// nn::hid touch screen for MKW: the window's fingers (and the mouse with MKW_MOUSE_TOUCH), from input/input_touch.c.
// Every read is one new sample, with no touches while nobody touches the screen. totk-pc-recomp has no touch overrides
// (TotK never reads the touch screen).
#include "host.h"
#include "input/input_touch.h"
#include "input/input_wsys.h"
#include "platform/platform.h"

// void nn::hid::InitializeTouchScreen()
static void ov_initialize_touch(Cpu *c) { (void)c; }

// int nn::hid::GetTouchScreenStates<16>(TouchScreenState<16> *out, int count): the newest of up to count samples first;
// one, the touches as they are now (the latch in input_touch.c keeps a short press for the next read).
static void ov_touch_states(Cpu *c) {
    uint8_t *out = arg_p(c, 0);
    int count = (int)arg_x(c, 1);
    if (!out || count < 1) {
        ret_x(c, 0);
        return;
    }
    if (!input_touch_mode()) input_touch_lift_all();   // the menu or a text entry opened, or MKW_TOUCH turned off
    input_touch_fill(out, plat_now_ns());
    ret_x(c, 1);
}

HOST_OVERRIDE("_ZN2nn3hid21InitializeTouchScreenEv", ov_initialize_touch);
HOST_OVERRIDE("_ZN2nn3hid20GetTouchScreenStatesILm16EEEiPNS0_16TouchScreenStateIXT_EEEi", ov_touch_states);
