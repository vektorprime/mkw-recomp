#include "ui/launcher/launcher_renderer.h"

#include <SDL3/SDL_hints.h>
#include <stdlib.h>
#include <string.h>

extern "C" void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

SDL_Renderer *launcher_create_renderer(SDL_Window *win) {
    const char *requested = SDL_GetHint(SDL_HINT_RENDER_DRIVER);
    if (requested && *requested) return SDL_CreateRenderer(win, nullptr);

#ifdef _WIN32
    return SDL_CreateRenderer(win, nullptr);   // Direct3D 11, as every release so far: the bugs below are Linux's
#else
    // Each SDL renderer fails on one Linux desktop. OpenGL can initialize but fail to present on GNOME Wayland
    // (EGL_BAD_SURFACE, #989); Vulkan flickers on KDE Plasma Wayland (16/12/2026, seen in twoxy's copy of this
    // launcher: the logo, the text and the buttons blinked at random, the background did not, and
    // SDL_RENDER_DRIVER=opengl stopped it). So OpenGL first except on GNOME, the other one if the first does not
    // start, then SDL's own choice, so the launcher can still show GPU diagnostics.
    const char *desktop = getenv("XDG_CURRENT_DESKTOP");
    const bool gnome = desktop && strstr(desktop, "GNOME");
    const char *order[] = {gnome ? "vulkan" : "opengl", gnome ? "opengl" : "vulkan"};
    for (const char *name : order) {
        if (SDL_Renderer *ren = SDL_CreateRenderer(win, name)) return ren;
        rt_log("launcher: %s renderer unavailable (%s)", name, SDL_GetError());
    }
    return SDL_CreateRenderer(win, nullptr);
#endif
}
