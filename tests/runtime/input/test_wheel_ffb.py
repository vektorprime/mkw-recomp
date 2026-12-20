"""How runtime/input/wheel_ffb.c finds a wheel's force feedback device (haptic_for), cut from the real source and run
against a fake SDL shaped like a Fanatec CSL DD under Windows (#1151): two joysticks with the wheel's USB id and three
haptic devices all named "FANATEC Wheel", where only the second joystick and the second haptic device open (the others
fail with "Resetting device"). The wheel was left without force feedback because only the first device of the
maker's name was tried.

With no route through the joysticks, the haptic device is picked by levels (#1225): the one named as the joystick
(a PXN VD6, vendor 36e6, which no maker table had), else one with the maker's name, else the only device on the
system with a constant force.

Usage: uv run pytest tests/runtime/input/test_wheel_ffb.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/wheel_ffb.c"

FAKE_SDL = r"""
#include <ctype.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
typedef uint32_t SDL_JoystickID;
typedef uint32_t SDL_HapticID;
typedef struct SDL_Joystick { SDL_JoystickID id; int open; } SDL_Joystick;
typedef struct SDL_Haptic { int via; } SDL_Haptic;
typedef int SDL_JoystickType;
static SDL_Joystick joys[2] = {{1, 1}, {2, 0}};   // joystick 1 is the one input.c reads; 2 opens force feedback
static SDL_Haptic opened = {0};
static const char *err = "";
static const char *SDL_GetError(void) { return err; }
static void SDL_free(void *p) { free(p); }
static size_t SDL_strlcpy(char *d, const char *s, size_t n) { snprintf(d, n, "%s", s); return strlen(s); }
static int SDL_tolower(int c) { return tolower(c); }
static char *SDL_strstr(const char *a, const char *b) { return strstr(a, b); }
static bool SDL_IsJoystickHaptic(SDL_Joystick *j) { (void)j; return true; }
static SDL_Haptic *SDL_OpenHapticFromJoystick(SDL_Joystick *j) {
    if (j->id != 2) { err = "Haptic error Resetting device"; return NULL; }
    opened.via = 100 + (int)j->id; return &opened;
}
static SDL_JoystickID *SDL_GetJoysticks(int *n) {
    SDL_JoystickID *v = malloc(2 * sizeof *v); v[0] = 1, v[1] = 2; *n = 2; return v;
}
static const char *SDL_GetJoystickNameForID(SDL_JoystickID id) { (void)id; return "FANATEC Wheel"; }
static uint16_t SDL_GetJoystickVendorForID(SDL_JoystickID id) { (void)id; return 0x0eb7; }
static uint16_t SDL_GetJoystickProductForID(SDL_JoystickID id) { (void)id; return 0x0020; }
static SDL_JoystickType SDL_GetJoystickTypeForID(SDL_JoystickID id) { (void)id; return 2; }
static uint16_t SDL_GetJoystickVendor(SDL_Joystick *j) { (void)j; return 0x0eb7; }
static uint16_t SDL_GetJoystickProduct(SDL_Joystick *j) { (void)j; return 0x0020; }
static SDL_JoystickID SDL_GetJoystickID(SDL_Joystick *j) { return j->id; }
static SDL_Joystick *SDL_GetJoystickFromID(SDL_JoystickID id) {
    for (int i = 0; i < 2; i++) if (joys[i].id == id && joys[i].open) return &joys[i];
    return NULL;
}
static SDL_Joystick *SDL_OpenJoystick(SDL_JoystickID id) {
    for (int i = 0; i < 2; i++) if (joys[i].id == id) { joys[i].open = 1; return &joys[i]; }
    return NULL;
}
static void SDL_CloseJoystick(SDL_Joystick *j) { j->open = 0; }
static SDL_HapticID *SDL_GetHaptics(int *n) {
    SDL_HapticID *v = malloc(3 * sizeof *v); v[0] = 3, v[1] = 4, v[2] = 5; *n = 3; return v;
}
static const char *SDL_GetHapticNameForID(SDL_HapticID id) { (void)id; return "FANATEC Wheel"; }
static SDL_Haptic *SDL_OpenHaptic(SDL_HapticID id) {
    if (id != 4) { err = "Haptic error Resetting device"; return NULL; }
    opened.via = (int)id; return &opened;
}
static const char *SDL_GetHapticName(SDL_Haptic *h) { (void)h; return "FANATEC Wheel"; }
static const char *SDL_GetJoystickName(SDL_Joystick *j) { (void)j; return "FANATEC Wheel"; }
static int SDL_strcasecmp(const char *a, const char *b) { return strcasecmp(a, b); }
#define SDL_HAPTIC_CONSTANT 1u
static uint32_t SDL_GetHapticFeatures(SDL_Haptic *h) { (void)h; return SDL_HAPTIC_CONSTANT; }
static void SDL_CloseHaptic(SDL_Haptic *h) { (void)h; }
"""

HARNESS = r"""
#include "fake_sdl.h"
#include "haptic_for.c"

int main(void) {
    // the wheel's other joystick opens force feedback (SDL_OpenHapticFromJoystick on joystick id 2)
    SDL_Haptic *h = haptic_for(&joys[0]);
    printf("joystick route: %d\n", h ? h->via : -1);
    if (!h || h->via != 102) return 1;
    // without it, the haptic devices of the maker's name are tried in turn: device 1 (id 4) opens after 0 fails
    joys[1].id = 9;   // no longer one of SDL_GetJoysticks's ids: only the haptic list is left
    h = haptic_for(&joys[0]);
    printf("haptic list: %d\n", h ? h->via : -1);
    if (!h || h->via != 4) return 2;
    puts("ok");
    return 0;
}
"""


def test_every_device_of_the_wheel_is_tried(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static SDL_Haptic *haptic_for(")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"fake_sdl.h": FAKE_SDL, "haptic_for.c": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("ok")


# A wheel SDL reads without force feedback, beside other haptic devices: argv[1] names the joystick, the rest are the
# haptic devices as name:constant (1 when it gives a constant force); prints the index of the one taken, or -1.
LEVELS = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef _WIN32
#include <strings.h>
#endif
#include <ctype.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
typedef uint32_t SDL_JoystickID;
typedef uint32_t SDL_HapticID;
typedef struct SDL_Joystick { int unused; } SDL_Joystick;
typedef struct SDL_Haptic { int idx; } SDL_Haptic;
typedef int SDL_JoystickType;
#define SDL_HAPTIC_CONSTANT 1u
static const char *jname, *names[8];
static int consts[8], nh;
static SDL_Haptic hs[8];
static const char *SDL_GetError(void) { return ""; }
static void SDL_free(void *p) { free(p); }
static size_t SDL_strlcpy(char *d, const char *s, size_t n) { snprintf(d, n, "%s", s); return strlen(s); }
static int SDL_tolower(int c) { return tolower(c); }
static char *SDL_strstr(const char *a, const char *b) { return strstr(a, b); }
static int SDL_strcasecmp(const char *a, const char *b) { return strcasecmp(a, b); }
static bool SDL_IsJoystickHaptic(SDL_Joystick *j) { (void)j; return false; }
static SDL_Haptic *SDL_OpenHapticFromJoystick(SDL_Joystick *j) { (void)j; return NULL; }
static SDL_JoystickID *SDL_GetJoysticks(int *n) { *n = 0; return NULL; }
static const char *SDL_GetJoystickNameForID(SDL_JoystickID id) { (void)id; return "?"; }
static uint16_t SDL_GetJoystickVendorForID(SDL_JoystickID id) { (void)id; return 0; }
static uint16_t SDL_GetJoystickProductForID(SDL_JoystickID id) { (void)id; return 0; }
static SDL_JoystickType SDL_GetJoystickTypeForID(SDL_JoystickID id) { (void)id; return 0; }
static uint16_t SDL_GetJoystickVendor(SDL_Joystick *j) { (void)j; return 0x36e6; }
static uint16_t SDL_GetJoystickProduct(SDL_Joystick *j) { (void)j; return 0x400f; }
static SDL_JoystickID SDL_GetJoystickID(SDL_Joystick *j) { (void)j; return 1; }
static SDL_Joystick *SDL_GetJoystickFromID(SDL_JoystickID id) { (void)id; return NULL; }
static SDL_Joystick *SDL_OpenJoystick(SDL_JoystickID id) { (void)id; return NULL; }
static void SDL_CloseJoystick(SDL_Joystick *j) { (void)j; }
static const char *SDL_GetJoystickName(SDL_Joystick *j) { (void)j; return jname; }
static SDL_HapticID *SDL_GetHaptics(int *n) {
    SDL_HapticID *v = malloc(8 * sizeof *v);
    for (int i = 0; i < nh; i++) v[i] = (SDL_HapticID)i;
    *n = nh;
    return v;
}
static const char *SDL_GetHapticNameForID(SDL_HapticID id) { return names[id]; }
static SDL_Haptic *SDL_OpenHaptic(SDL_HapticID id) { hs[id].idx = (int)id; return &hs[id]; }
static const char *SDL_GetHapticName(SDL_Haptic *h) { return names[h->idx]; }
static uint32_t SDL_GetHapticFeatures(SDL_Haptic *h) { return consts[h->idx] ? SDL_HAPTIC_CONSTANT : 0; }
static void SDL_CloseHaptic(SDL_Haptic *h) { (void)h; }
#include "haptic_for.c"
int main(int argc, char **argv) {
    jname = argv[1];
    for (int i = 2; i < argc && nh < 8; i++, nh++) {
        char *c = strrchr(argv[i], ':');
        *c = 0, names[nh] = argv[i], consts[nh] = atoi(c + 1);
    }
    SDL_Joystick j = {0};
    SDL_Haptic *h = haptic_for(&j);
    printf("taken %d\n", h ? h->idx : -1);
    return 0;
}
"""


@pytest.mark.parametrize(
    ("args", "taken"),
    [
        (["PXN VD6", "Xbox Controller:0", "PXN VD6:1"], 1),  # #1225: named as the joystick, no table entry needed
        (["Wheel X", "Gamepad:0", "Generic FFB:1"], 1),  # none named: the only one with a constant force
        (["Wheel X", "FFB A:1", "FFB B:1"], -1),  # two could be it: none taken rather than a guess
        (["Wheel X", "Lone device:0"], 0),  # the only device on the system, as before
    ],
)
def test_the_wheels_haptic_device_by_levels(tmp_path: Path, args: list[str], taken: int) -> None:
    cut = srccut.function(SOURCE, "static SDL_Haptic *haptic_for(")
    r = srccut.run(srccut.build(tmp_path, LEVELS, {"haptic_for.c": cut}), *args)
    assert r.returncode == 0 and f"taken {taken}" in r.stdout, r.stdout + r.stderr
