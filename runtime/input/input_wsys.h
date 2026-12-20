// Between input.c (gamepad, merging, scripts) and the keyboard and mouse of the window system's back end (input_sdl.c).
// Any thread.
#pragma once
#include <stdint.h>

// ---- what the back end provides
int ikb_foreground(void);                     // the game window is in front: keys count
int ikb_down(int key);                        // key id (input_map.h KEY_*) held, mouse buttons included
int ikb_escape(void);                         // Esc held (no key id: it belongs to the menu)
int ikb_captured(void);                       // the cursor is captured for the mouse camera
void ikb_mouse_take(int32_t *dx, int32_t *dy);   // raw mouse motion since the last call, in counts
void ikb_cursor_update(void);                 // what input_cursor_allowed says may have changed
void ikb_menu_closed(void);                   // the menu closed: a capture that Esc gave up comes back

// ---- what input.c provides the back end
int input_cursor_allowed(void);               // no text entry or menu open, the mouse camera and the keyboard and mouse on, input not disabled
// What reaches the game's touch screen (input_touch.c): 0 nothing (MKW_TOUCH off, a text entry, the menu or a plugin's
// overlay open, input disabled), 1 the window's fingers, 2 the left mouse button too (MKW_MOUSE_TOUCH; the cursor is
// then never captured for the mouse camera)
int input_touch_mode(void);
