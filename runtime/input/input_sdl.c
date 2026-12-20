// The SDL3 back end of the keyboard and the mouse (input_wsys.h; input.c merges them with the gamepad): SDL scancodes to
// the key ids of input_map.h, the mouse camera's relative motion and the cursor capture (SDL's relative mouse mode).
// Key and button state comes from the window's events (window thread) and is read by any thread. Keys and their map:
// runtime/input/README.md.
//
// The capture follows totk-pc-recomp's Win32 back end (input_win.c): captured while the window has the focus, the mouse
// camera is on and no text entry or menu is open; Esc releases it until a click in the window (and closing the menu
// opened by that Esc gives it back); losing the focus releases it until the window has the focus again.
#include <stdlib.h>
#include <string.h>

#include <SDL3/SDL.h>

#include "gfx.h"
#include "host.h"
#include "input.h"
#include "input_map.h"
#include "input_sdl.h"
#include "input_touch.h"
#include "input_wsys.h"
#include "platform/platform.h"

static SDL_Window *win;
static volatile uint8_t key_held[KEY_COUNT];
static volatile int32_t esc_held, f8_held, focused;
static volatile int32_t mouse_dx, mouse_dy;   // relative motion since the last ikb_mouse_take, whole counts
static float rem_x, rem_y;                    // window thread: the fractions SDL reported beyond them
static volatile int32_t captured;             // relative mouse mode is on
enum { CUR_REL = 1, CUR_ESC = 2 };            // as totk-pc-recomp's input_win.c: released by Esc or a click elsewhere; by Esc
static volatile int32_t cur_rel, cur_suspend, cur_pending;
static uint32_t wake_event;                   // SDL_RegisterEvents: wakes the window thread for a cursor change

// SDL scancode of a key id, 0 for an id without a key (the mouse buttons).
static SDL_Scancode key_sc(int key) {
    if (key >= KEY_A && key <= KEY_Z) return (SDL_Scancode)(SDL_SCANCODE_A + (key - KEY_A));
    if (key >= KEY_1 && key <= KEY_9) return (SDL_Scancode)(SDL_SCANCODE_1 + (key - KEY_1));
    if (key >= KEY_NUM1 && key <= KEY_NUM9) return (SDL_Scancode)(SDL_SCANCODE_KP_1 + (key - KEY_NUM1));
    switch (key) {
    case KEY_0: return SDL_SCANCODE_0;
    case KEY_NUM0: return SDL_SCANCODE_KP_0;
    case KEY_SPACE: return SDL_SCANCODE_SPACE;
    case KEY_TAB: return SDL_SCANCODE_TAB;
    case KEY_LSHIFT: return SDL_SCANCODE_LSHIFT;
    case KEY_LCTRL: return SDL_SCANCODE_LCTRL;
    case KEY_UP: return SDL_SCANCODE_UP;
    case KEY_DOWN: return SDL_SCANCODE_DOWN;
    case KEY_LEFT: return SDL_SCANCODE_LEFT;
    case KEY_RIGHT: return SDL_SCANCODE_RIGHT;
    case KEY_ENTER: return SDL_SCANCODE_RETURN;
    case KEY_BACKSPACE: return SDL_SCANCODE_BACKSPACE;
    case KEY_RSHIFT: return SDL_SCANCODE_RSHIFT;
    case KEY_RCTRL: return SDL_SCANCODE_RCTRL;
    case KEY_LALT: return SDL_SCANCODE_LALT;
    case KEY_CAPSLOCK: return SDL_SCANCODE_CAPSLOCK;
    case KEY_INSERT: return SDL_SCANCODE_INSERT;
    case KEY_DELETE: return SDL_SCANCODE_DELETE;
    case KEY_HOME: return SDL_SCANCODE_HOME;
    case KEY_END: return SDL_SCANCODE_END;
    case KEY_PAGEUP: return SDL_SCANCODE_PAGEUP;
    case KEY_PAGEDOWN: return SDL_SCANCODE_PAGEDOWN;
    case KEY_F2: return SDL_SCANCODE_F2;
    case KEY_F3: return SDL_SCANCODE_F3;
    case KEY_F4: return SDL_SCANCODE_F4;
    case KEY_F5: return SDL_SCANCODE_F5;
    case KEY_F6: return SDL_SCANCODE_F6;
    case KEY_F7: return SDL_SCANCODE_F7;
    case KEY_F9: return SDL_SCANCODE_F9;
    case KEY_F12: return SDL_SCANCODE_F12;
    case KEY_NUM_ADD: return SDL_SCANCODE_KP_PLUS;
    case KEY_NUM_SUB: return SDL_SCANCODE_KP_MINUS;
    case KEY_NUM_MUL: return SDL_SCANCODE_KP_MULTIPLY;
    case KEY_NUM_DIV: return SDL_SCANCODE_KP_DIVIDE;
    case KEY_NUM_DECIMAL: return SDL_SCANCODE_KP_PERIOD;
    case KEY_MINUS: return SDL_SCANCODE_MINUS;
    case KEY_EQUALS: return SDL_SCANCODE_EQUALS;
    case KEY_LBRACKET: return SDL_SCANCODE_LEFTBRACKET;
    case KEY_RBRACKET: return SDL_SCANCODE_RIGHTBRACKET;
    case KEY_SEMICOLON: return SDL_SCANCODE_SEMICOLON;
    case KEY_APOSTROPHE: return SDL_SCANCODE_APOSTROPHE;
    case KEY_COMMA: return SDL_SCANCODE_COMMA;
    case KEY_PERIOD: return SDL_SCANCODE_PERIOD;
    case KEY_SLASH: return SDL_SCANCODE_SLASH;
    case KEY_BACKSLASH: return SDL_SCANCODE_BACKSLASH;
    case KEY_GRAVE: return SDL_SCANCODE_GRAVE;
    }
    return SDL_SCANCODE_UNKNOWN;
}

// The key id of a scancode (the inverse of key_sc, built on first use), 0 for none.
static int key_of_sc(SDL_Scancode sc) {
    static uint8_t map[SDL_SCANCODE_COUNT];
    static int built;
    if (!built) {
        for (int k = 1; k < KEY_COUNT; k++) {
            SDL_Scancode s = key_sc(k);
            if (s != SDL_SCANCODE_UNKNOWN) map[s] = (uint8_t)k;
        }
        built = 1;
    }
    return sc > 0 && sc < SDL_SCANCODE_COUNT ? map[sc] : 0;
}

static int mouse_key(uint8_t button) {
    switch (button) {
    case SDL_BUTTON_LEFT: return KEY_MOUSE_L;
    case SDL_BUTTON_RIGHT: return KEY_MOUSE_R;
    case SDL_BUTTON_MIDDLE: return KEY_MOUSE_M;
    case SDL_BUTTON_X1: return KEY_MOUSE_X1;
    case SDL_BUTTON_X2: return KEY_MOUSE_X2;
    }
    return 0;
}

uint32_t input_key_char(int key) {
    if (key < KEY_MINUS || key > KEY_GRAVE) return 0;
    SDL_Keycode k = SDL_GetKeyFromScancode(key_sc(key), SDL_KMOD_NONE, false);
    return k & SDLK_SCANCODE_MASK ? 0 : (uint32_t)k;   // a keycode with the mask bit names no character
}

int input_flight_key(void) { return focused && f8_held; }

int input_sdl_key(SDL_Scancode sc) { return key_of_sc(sc); }

int input_hack_key(int which) {
    static const int keys[] = {[HACK_KEY_TURBO] = KEY_F2, [HACK_KEY_FREEZE] = KEY_F3, [HACK_KEY_STEP] = KEY_F4,
                               [HACK_KEY_PAUSE] = KEY_F5};
    return (focused && key_held[keys[which]]) || input_pad_hack(which);
}

// ---- the cursor (window thread)
static void cursor_apply(void) {
    __atomic_store_n(&cur_pending, 0, __ATOMIC_RELAXED);
    if (!win) return;
    int want = focused && !(cur_rel & CUR_REL) && !cur_suspend && input_cursor_allowed() &&
               !(SDL_GetWindowFlags(win) & SDL_WINDOW_MINIMIZED);
    if (want == captured) return;
    if (!SDL_SetWindowRelativeMouseMode(win, want)) {
        rt_log("input: relative mouse mode %s failed (%s)", want ? "on" : "off", SDL_GetError());
        return;
    }
    plat_xchg32(&mouse_dx, 0);
    plat_xchg32(&mouse_dy, 0);
    rem_x = rem_y = 0;
    plat_xchg32(&captured, want);
    // A release with the mouse untouched (the menu opened from the pad, or by a mod) left the overlay off the screen of
    // a borderless fullscreen window: the monitor kept the game's last frame while every present had the overlay in
    // it, until the mouse moved or the window was activated again (Windows 11, SDL 3.4, 06/12/2026; no focus change
    // and no swapchain event in the log). Windows applies the cursor SDL now shows at the next mouse message only;
    // moving the mouse by nothing here is that message. With it the overlay showed at once. Only in a window with the
    // focus: a release because another window took it must not bring the pointer back here.
    if (!want && focused) {
        float x = 0, y = 0;
        SDL_GetMouseState(&x, &y);
        SDL_WarpMouseInWindow(win, x, y);
    }
}

// Any thread: the window thread applies the change at its next event.
void ikb_cursor_update(void) {
    plat_xchg32(&cur_pending, 1);
    if (wake_event) {
        SDL_Event e = {.user = {.type = wake_event}};
        SDL_PushEvent(&e);
    }
}

void input_cursor_suspend(int on) {
    plat_xchg32(&cur_suspend, on != 0);
    ikb_cursor_update();
}

int input_cursor_released(void) { return (cur_rel & CUR_REL) != 0; }

void ikb_menu_closed(void) {
    int32_t o = cur_rel;
    if (o & CUR_ESC) plat_cas32(&cur_rel, 0, o);
}

void input_sdl_window(SDL_Window *w) {
    win = w;
    wake_event = SDL_RegisterEvents(1);
    plat_xchg32(&focused, (SDL_GetWindowFlags(w) & SDL_WINDOW_INPUT_FOCUS) != 0);
    cursor_apply();
}

void input_sdl_idle(void) {
    if (cur_pending) cursor_apply();
}

enum { SCREEN_IDLE_MS = 5 * 60 * 1000, AXIS_WAKE = 11000 };
static uint64_t input_at_ms;

static int wakes_screen(const SDL_Event *e) {
    switch (e->type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_MOUSE_MOTION:
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_WHEEL:
    case SDL_EVENT_FINGER_DOWN:
    case SDL_EVENT_GAMEPAD_BUTTON_DOWN:
    case SDL_EVENT_JOYSTICK_BUTTON_DOWN:
    case SDL_EVENT_JOYSTICK_HAT_MOTION:
        return 1;
    case SDL_EVENT_GAMEPAD_AXIS_MOTION:
        return abs(e->gaxis.value) > AXIS_WAKE;
    }
    return 0;
}

static uint64_t now_ms(void) { return plat_now_ns() / 1000000u; }

static void note_input(const SDL_Event *e) {
    if (wakes_screen(e)) input_at_ms = now_ms();
}

void input_sdl_screen_keep(void) {
    uint64_t now = now_ms();
    if (!input_at_ms) input_at_ms = now;
    int want = now - input_at_ms < SCREEN_IDLE_MS;
    if (want == !SDL_ScreenSaverEnabled()) return;
    if (want) {
        SDL_DisableScreenSaver();
        rt_log("input: input again: the screen stays on");
    } else {
        SDL_EnableScreenSaver();
        rt_log("input: no input for %d minutes: the screen may sleep", SCREEN_IDLE_MS / 60000);
    }
}

// A click SDL made up from a touch (SDL_HINT_TOUCH_MOUSE_EVENTS): the touch reaches the game as itself (touch below),
// not as the left button's binding nor as a click that captures the cursor
static int touch_click(const SDL_Event *e) {
    return (e->type == SDL_EVENT_MOUSE_BUTTON_DOWN || e->type == SDL_EVENT_MOUSE_BUTTON_UP) &&
           e->button.which == SDL_TOUCH_MOUSEID;
}

// The left button is a finger (MKW_MOUSE_TOUCH, input_touch_mode 2): held from a press on the picture
static int mouse_finger;

// ---- the touch screen (window thread): the window's fingers, and the left button as one with MKW_MOUSE_TOUCH, to the
// game's panel (input_touch.c). A finger put down outside the picture (the bars) is not a touch; one that moves out of
// it keeps its last point. Lifts count while the game's input is blocked (a finger held as the menu opens).
static void touch_at(uint64_t id, float nx, float ny, int first) {
    float pic[4], px, py;
    gfx_picture_rect(pic);
    if (input_touch_panel(nx, ny, pic, &px, &py)) input_touch_event(id, 1, px, py);
    else if (first) input_touch_event(id, 0, 0, 0);
}

static void touch(const SDL_Event *e) {
    switch (e->type) {
    case SDL_EVENT_FINGER_DOWN:
    case SDL_EVENT_FINGER_MOTION:
        if (e->tfinger.touchID != SDL_MOUSE_TOUCHID && input_touch_mode())
            touch_at(e->tfinger.fingerID, e->tfinger.x, e->tfinger.y, e->type == SDL_EVENT_FINGER_DOWN);
        break;
    case SDL_EVENT_FINGER_UP:
    case SDL_EVENT_FINGER_CANCELED:
        input_touch_event(e->tfinger.fingerID, 0, 0, 0);
        break;
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_MOTION: {
        int down = e->type == SDL_EVENT_MOUSE_BUTTON_DOWN;
        if (down ? e->button.button != SDL_BUTTON_LEFT || e->button.which == SDL_TOUCH_MOUSEID : !mouse_finger) break;
        int w = 0, h = 0;
        if (!win || input_touch_mode() != 2 || !SDL_GetWindowSize(win, &w, &h) || w <= 0 || h <= 0) break;
        float x = down ? e->button.x : e->motion.x, y = down ? e->button.y : e->motion.y;
        if (down) mouse_finger = 1;
        touch_at(TOUCH_MOUSE_FINGER, x / (float)w, y / (float)h, down);
        break;
    }
    case SDL_EVENT_MOUSE_BUTTON_UP:
        if (e->button.button == SDL_BUTTON_LEFT && mouse_finger) {
            mouse_finger = 0;
            input_touch_event(TOUCH_MOUSE_FINGER, 0, 0, 0);
        }
        break;
    }
}

// The keys and mouse buttons held (key_held, esc_held, f8_held), from a key or button event of either window.
static void hold(const SDL_Event *e) {
    if (e->type == SDL_EVENT_KEY_DOWN || e->type == SDL_EVENT_KEY_UP) {
        int down = e->type == SDL_EVENT_KEY_DOWN;
        if (e->key.scancode == SDL_SCANCODE_ESCAPE) plat_xchg32(&esc_held, down);
        if (e->key.scancode == SDL_SCANCODE_F8) plat_xchg32(&f8_held, down);
        int k = key_of_sc(e->key.scancode);
        if (k) key_held[k] = (uint8_t)down;
    } else if ((e->type == SDL_EVENT_MOUSE_BUTTON_DOWN || e->type == SDL_EVENT_MOUSE_BUTTON_UP) && !touch_click(e)) {
        int k = mouse_key(e->button.button);
        if (k == KEY_MOUSE_L && e->type == SDL_EVENT_MOUSE_BUTTON_DOWN && input_touch_mode() == 2) k = 0;   // a finger
        if (k) key_held[k] = (uint8_t)(e->type == SDL_EVENT_MOUSE_BUTTON_DOWN);
    }
}

static void let_go(void) {
    memset((void *)key_held, 0, sizeof key_held);
    plat_xchg32(&esc_held, 0);
    plat_xchg32(&f8_held, 0);
}

// The start screen's window (ui/launcher/launcher.cpp, ui/shell/host/shell_host.cpp) never reached key_held, so a
// binding's capture in its Settings > Controls saw no key at all (#1080: keyboard-only players kept the defaults). Its
// keys and buttons count while it has the focus, with no cursor capture and no Esc opening the game's menu; e NULL
// when it closes, so a key held then (Enter on Play) is not held in the game.
void input_sdl_menu_event(SDL_Window *w, const SDL_Event *e) {
    if (!e) {
        let_go();
        plat_xchg32(&focused, 0);
        return;
    }
    note_input(e);
    plat_xchg32(&focused, (SDL_GetWindowFlags(w) & SDL_WINDOW_INPUT_FOCUS) != 0);
    if (e->type == SDL_EVENT_WINDOW_FOCUS_LOST) let_go();   // the key-ups go elsewhere
    else hold(e);
}

void input_sdl_event(const SDL_Event *e) {
    note_input(e);
    hold(e);
    touch(e);
    switch (e->type) {
    case SDL_EVENT_KEY_DOWN:
        // Esc is unbound in the game layout: it releases the cursor and opens the menu (ui/menu/menu_sdl.cpp)
        if (e->key.scancode == SDL_SCANCODE_ESCAPE && !e->key.repeat && !(cur_rel & CUR_REL))
            plat_xchg32(&cur_rel, CUR_REL | CUR_ESC);
        break;
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
        if ((cur_rel & CUR_REL) && !touch_click(e)) plat_xchg32(&cur_rel, 0);   // a click in the window captures again
        break;
    case SDL_EVENT_MOUSE_MOTION:
        if (captured) {
            rem_x += e->motion.xrel;
            rem_y += e->motion.yrel;
            int32_t dx = (int32_t)rem_x, dy = (int32_t)rem_y;
            rem_x -= (float)dx, rem_y -= (float)dy;
            if (dx) plat_add32(&mouse_dx, dx);
            if (dy) plat_add32(&mouse_dy, dy);
        }
        break;
    case SDL_EVENT_WINDOW_FOCUS_GAINED:
        plat_xchg32(&focused, 1);
        break;
    case SDL_EVENT_WINDOW_FOCUS_LOST:
        plat_xchg32(&focused, 0);
        plat_xchg32(&cur_rel, 0);   // coming back (Alt+Tab) captures again
        let_go();                   // the key-ups go elsewhere
        mouse_finger = 0;
        input_touch_lift_all();
        break;
    }
    cursor_apply();
}

// ---- input_wsys.h
int ikb_foreground(void) { return focused != 0; }
int ikb_down(int key) { return key > 0 && key < KEY_COUNT && key_held[key]; }
int ikb_escape(void) { return esc_held != 0; }
int ikb_captured(void) { return captured != 0; }

void ikb_mouse_take(int32_t *dx, int32_t *dy) {
    *dx = plat_xchg32(&mouse_dx, 0);
    *dy = plat_xchg32(&mouse_dy, 0);
}
