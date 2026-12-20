"""How runtime/input/wheel.c's input_wheel_map treats the joysticks SDL lists, cut from the real source and run against
a fake SDL: a gamepad, and a controller SDL sees only as a joystick (a GameSir Nova Pro in its Switch mode,
discussion #1187: "Pro Controller" 057e:2009, no mapping). The second left nothing in the log, so nobody could tell
whether SDL saw it at all; now it is named once, with its USB id, however many rescans follow. And input_wheel_hint:
the player's gamecontrollerdb.txt, else the community's mappings the setup fetched (sdl-gamecontrollerdb.txt).

Usage: uv run pytest tests/runtime/input/test_wheel.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/wheel.c"

FAKE_SDL = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
typedef uint32_t SDL_JoystickID;
typedef int SDL_JoystickType;
typedef struct { uint8_t data[16]; } SDL_GUID;
typedef struct SDL_Joystick { int unused; } SDL_Joystick;
enum { SDL_JOYSTICK_TYPE_GAMEPAD = 1, SDL_JOYSTICK_TYPE_WHEEL = 2 };
static int opened;
static void SDL_free(void *p) { free(p); }
static const char *SDL_GetError(void) { return ""; }
static SDL_JoystickID *SDL_GetJoysticks(int *n) {
    SDL_JoystickID *v = malloc(2 * sizeof *v); v[0] = 1, v[1] = 2; *n = 2; return v;
}
static bool SDL_IsGamepad(SDL_JoystickID id) { return id == 1; }
static const char *SDL_GetJoystickNameForID(SDL_JoystickID id) { return id == 1 ? "Xbox Controller" : "Pro Controller"; }
static uint16_t SDL_GetJoystickVendorForID(SDL_JoystickID id) { return id == 1 ? 0x045e : 0x057e; }
static uint16_t SDL_GetJoystickProductForID(SDL_JoystickID id) { return id == 1 ? 0x028e : 0x2009; }
static SDL_JoystickType SDL_GetJoystickTypeForID(SDL_JoystickID id) { return id == 1 ? SDL_JOYSTICK_TYPE_GAMEPAD : 0; }
static SDL_Joystick *SDL_OpenJoystick(SDL_JoystickID id) { (void)id; opened++; return NULL; }
static int SDL_GetNumJoystickAxes(SDL_Joystick *j) { (void)j; return 0; }
static int SDL_GetNumJoystickButtons(SDL_Joystick *j) { (void)j; return 0; }
static int SDL_GetNumJoystickHats(SDL_Joystick *j) { (void)j; return 0; }
static const char *SDL_GetJoystickName(SDL_Joystick *j) { (void)j; return ""; }
static SDL_GUID SDL_GetJoystickGUID(SDL_Joystick *j) { (void)j; SDL_GUID g = {{0}}; return g; }
static void SDL_GUIDToString(SDL_GUID g, char *s, int n) { (void)g; snprintf(s, (size_t)n, "0"); }
static int SDL_AddGamepadMapping(const char *m) { (void)m; return 0; }
static void SDL_CloseJoystick(SDL_Joystick *j) { (void)j; }
enum { TRIED_MAX = 16 };
static SDL_JoystickID tried[TRIED_MAX];
static int ntried;
"""

HARNESS = r"""
#include "fake_sdl.h"
#include "cut.c"

int main(void) {
    input_wheel_map();
    input_wheel_map();   // the rescan names nobody again
    printf("opened %d\n", opened);
    return 0;
}
"""


def test_a_joystick_that_is_not_a_gamepad_is_named_once(tmp_path: Path) -> None:
    cut = "\n".join(
        srccut.function(SOURCE, head)
        for head in (
            "static int was_tried(",
            "static int wheel_mapping(",
            "static void log_other_joystick(",
            "void input_wheel_map(void)",
        )
    )
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"fake_sdl.h": FAKE_SDL, "cut.c": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    named = [s for s in lines if s.startswith("input: joystick")]
    assert named == [
        'input: joystick "Pro Controller" 057e:2009 (type 0) is not a gamepad: SDL has no mapping for it (a line for '
        "it in gamecontrollerdb.txt in the game folder adds one)"
    ]
    assert "Xbox" not in r.stdout   # a gamepad is left to the gamepad lines
    assert lines[-1] == "opened 0"   # only a wheel is opened


HINT = r"""
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
#define CFG_GAME_DIR_MAX 1024
#define SDL_HINT_GAMECONTROLLERCONFIG_FILE "SDL_GAMECONTROLLERCONFIG_FILE"
static const char *game_dir;
static const char *cfg_game_dir(void) { return game_dir; }
static int plat_file_exists(const char *p) { FILE *f = fopen(p, "rb"); if (f) fclose(f); return f != NULL; }
static bool SDL_SetHint(const char *k, const char *v) { printf("hint %s=%s\n", k, v); return true; }
#include "cut.c"
int main(int argc, char **argv) { game_dir = argc > 1 ? argv[1] : ""; input_wheel_hint(); return 0; }
"""


def test_mappings_are_the_players_else_the_fetched_ones(tmp_path: Path) -> None:
    """The player's gamecontrollerdb.txt wins; without it the community's file the setup fetched
    (sdl-gamecontrollerdb.txt, tools/prepare/libs.tsv) gives SDL the mappings of controllers it does not know."""
    exe = srccut.build(tmp_path, HINT, {"cut.c": srccut.function(SOURCE, "void input_wheel_hint(void)")})
    game = tmp_path / "game"
    game.mkdir()

    def hint() -> list[str]:
        r = srccut.run(exe, str(game))
        assert r.returncode == 0, r.stderr
        return [line for line in r.stdout.splitlines() if line.startswith("hint")]

    assert hint() == []
    (game / "sdl-gamecontrollerdb.txt").write_text("")
    assert hint() == [f"hint SDL_GAMECONTROLLERCONFIG_FILE={game}/sdl-gamecontrollerdb.txt"]
    (game / "gamecontrollerdb.txt").write_text("")
    assert hint() == [f"hint SDL_GAMECONTROLLERCONFIG_FILE={game}/gamecontrollerdb.txt"]


SEEN_OFF = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct SDL_Gamepad { int type; } SDL_Gamepad;
typedef uint32_t SDL_JoystickID;
enum { SDL_JOYSTICK_TYPE_GAMEPAD = 1, SDL_JOYSTICK_TYPE_WHEEL = 2 };
#define WHEEL_AXES 8
typedef struct {
    int present, player, off;
    float angle, steer, throttle, brake, clutch;
    int axes, buttons, ffb;
    int16_t raw[WHEEL_AXES];
    uint64_t raw_buttons;
    uint16_t vendor, product;
    char name[64];
} WheelState;
static SDL_Gamepad *cur;
static SDL_JoystickID SDL_GetGamepadID(SDL_Gamepad *g) { cur = g; return 1; }
static int SDL_GetJoystickTypeForID(SDL_JoystickID id) { (void)id; return cur->type; }
static const char *SDL_GetGamepadName(SDL_Gamepad *g) { (void)g; return "PXN VD6"; }
static void SDL_strlcpy(char *d, const char *s, size_t n) { snprintf(d, n, "%s", s); }
static struct { int on; } W;
static void settings(void) {}
static int slock;
static void plat_mutex_lock(int *m) { (void)m; }
static void plat_mutex_unlock(int *m) { (void)m; }
static uint64_t kern_now_ns(void) { return 1; }
static WheelState last;
static uint64_t last_ns;
static int last_drift;
#include "cut.c"
int main(void) {
    SDL_Gamepad pad = {SDL_JOYSTICK_TYPE_GAMEPAD}, wheel = {SDL_JOYSTICK_TYPE_WHEEL};
    WheelState s;
    W.on = 0;
    wheel_seen_off(&pad, 0);
    wheel_state(&s);
    printf("gamepad, off: present %d\n", s.present);
    W.on = 1;
    wheel_seen_off(&wheel, 0);
    wheel_state(&s);
    printf("wheel, on: present %d\n", s.present);
    W.on = 0;
    wheel_seen_off(&wheel, -1);
    wheel_state(&s);
    printf("wheel, off, host UI read: present %d\n", s.present);
    wheel_seen_off(&wheel, 0);
    wheel_state(&s);
    printf("wheel, off: present %d off %d name %s\n", s.present, s.off, s.name);
    return 0;
}
"""


def test_a_wheel_with_the_wheel_mode_off_keeps_its_menu_page(tmp_path: Path) -> None:
    """#1225: with wheel = 0 in mkw.ini the Racing wheel page went away, and with it the switch to turn the mode back
    on. A wheel read as a gamepad is now published as present and off (only by the game's player's poll), so the page
    shows that switch; a gamepad, or a wheel with the mode on (wheel_read's), is not."""
    cut = "\n".join(srccut.function(SOURCE, head) for head in ("void wheel_seen_off(", "void wheel_state("))
    r = srccut.run(srccut.build(tmp_path, SEEN_OFF, {"cut.c": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [
        "gamepad, off: present 0",
        "wheel, on: present 0",
        "wheel, off, host UI read: present 0",
        "wheel, off: present 1 off 1 name PXN VD6",
    ]
