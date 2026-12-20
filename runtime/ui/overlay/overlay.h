// The native in-game overlay (overlay_host.cpp): with MKW_UI=native (shell.h shell_native; classic is the default)
// F1, Esc and the controller's menu shortcut show this instead of the classic menu (ui/menu/menu.cpp layout_menu), in
// the look of the start screen (ui/kit): tabs Game, the mods' own (mkw_ui.h MKW_UI_TAB_OVERLAY), Settings and Mods,
// and the mods' toasts over the picture while it is closed. When the game itself asks for text (nn::swkbd) it shows
// the kit's number pad or keyboard, open or not (overlay_entry.h). With MKW_UI=classic nothing here draws.
//
// It is not a second menu beside the classic one: the open state, the game's idle pad while it is open and until every
// button is up after it closes (input.h input_menu), the Dear ImGui context, its Vulkan back end, the HDR composition
// and the present path's calls are the menu's own (menu.h). These are the few calls the menu and the plugins' overlay
// make into it; all but overlay_sdl_event on the present thread, under the present lock.
#pragma once

#include <stdint.h>

#include "ui/menu/menu.h"

#ifdef __cplusplus
extern "C" {
#endif

union SDL_Event;

// menu_overlay_frame, with the menu closed: 1 while the overlay has something to draw anyway (a toast, the picture
// going back to its place after a close, the text entry's sheet sliding away, and once at the start so that its fonts
// are made before a race).
int overlay_wanted(void);
// menu_overlay_frame, with the menu closed: 1 when a mod's popup (mkw_ui.h MkwUiApi.popup) is wanted and the native
// overlay can show it now; the caller opens the menu for it (past a plugin that holds the menu: the popup is the
// runtime's), and the overlay goes again when the popup closes. Not while the game's text entry is up.
int overlay_popup_opens(void);
// menu_overlay_frame, every frame before the fonts: 1 when the player chose the other interface in Settings
// (shell.h shell_switch_wanted) and the menu changes to it now; the caller makes the fonts again (the native one's
// are in the same atlas) and opens the menu afresh. Not while the game's text entry is up.
int overlay_switch(void);
// menu.cpp fonts_up, after menu_look_fonts and before the atlas becomes a texture: the kit's fonts for the menu
// language into the same atlas, at the menu's scale. Nothing with MKW_UI=classic.
void overlay_fonts(float scale);
// menu.cpp fonts_up, after the atlas's ClearInputData: the system fonts' files overlay_fonts read go (shell_look.h
// ReleaseFontFiles), as the atlas no longer points at them.
void overlay_fonts_uploaded(void);
// menu_overlay_frame, between ImGui::NewFrame and ImGui::Render, where the menu is laid out. open: menu_is_open.
// 1: the overlay drew what there is, the game's text entry (ui/menu/text_entry.h) included (the menu's layout and its
// keypad are not called); 0: MKW_UI=classic, or the fonts could not be made (the classic menu and keypad then).
int overlay_frame(const MenuTarget *t, int open);
// ui/menu/menu_sdl.cpp, the window thread: every event of the game's window, density the pixels per window unit. It
// only looks (the menu and Dear ImGui get the event as before) and only while the menu is open or the game's text
// entry is up.
void overlay_sdl_event(const union SDL_Event *e, float density);
// plugin/plugin_overlay.cpp picture_frame: the height in pixels the overlay wants the game's picture at for this
// frame (the whole picture_h while it moves, the Game tab's tile otherwise), 0 when it shows none.
int overlay_picture_height(int picture_h);
// menu.cpp menu_fps_active: 1 when the native overlay is currently opaque on screen and can be redrawn on its own
// cadence (MKW_MENU_FPS=30|60) without waiting for a new game frame.
int overlay_can_redraw(void);
// menu.cpp menu_fps_pauses_fg: 1 while the native overlay is open or finishing its close transition, so frame
// generation stays paused across the single transition frame that recaptures the picture on close.
int overlay_active_for_menu_fps(void);

// (plugin/plugin_overlay.cpp) what the overlay asks back while it lays out: the game's picture of this present as
// Dear ImGui's texture id with its size, 0 when there is none (an HDR10 swapchain, no image); and the id of a
// plugin's texture (MkwUiApi.texture_create) that a mod's page or canvas names, 0 while it cannot be sampled.
uint64_t plugins_overlay_picture_id(uint32_t *w, uint32_t *h);
int plugins_overlay_picture_ready(void);
uint64_t plugins_overlay_texture_id(uint32_t handle);

#ifdef __cplusplus
}
#endif
