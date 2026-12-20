"""The gamepad bindings of the host's own actions in runtime/input/input_map.c (Mute Toggle, First-Person Camera; #1133:
the camera on a wheel or controller button), built from the real source with its real headers:

- a `pad:` entry on MUTE or FPCAM binds (it was refused: keys only) and the pad's press reports the action's bit, which
  input.c takes out of the game's buttons (INPUT_HOST_BITS) and does itself;
- binding the camera from the menu (input_map_set_pad) is not undone when every game button is back at its default:
  the "back to the layout's defaults" reset copied the default pad tables over the host's row;
- the stick directions still take no gamepad button;
- the shake action (discussion #1203) takes a key and a gamepad button, and both report its bit (INPUT_SHAKE_BIT): the
  keys' table passed only the game's buttons.

Usage: uv run pytest tests/runtime/input/test_input_map.py
"""

from __future__ import annotations

import re
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input_map.c"
HEADERS = ("runtime/input/input_map.h", "runtime/input/input.h")

STUBS = {
    "cfg.h": "static const char *cfg_get(const char *k) { (void)k; return 0; }\n"
    'static const char *cfg_value(const char *k) { (void)k; return ""; }\n',
    "host.h": "#include <stdio.h>\n#include <string.h>\n#define rt_log(...) (printf(__VA_ARGS__), putchar('\\n'))\n",
}

HARNESS = r"""
#include <assert.h>
#include <stdio.h>
#include "input_map.c"

int main(void) {
    uint8_t down[PAD_COUNT] = {0};
    // a bind line takes a controller button for the host's actions
    assert(input_map_bind("FPCAM", "key:p, pad:back"));
    uint8_t p[8];
    assert(input_map_pads_of(&input_map, B_FPCAM, PAD_LAYOUT_XBOX, p, 8) == 1 && p[0] == PAD_BACK);
    down[PAD_BACK] = 1;
    uint64_t b = input_map_pad_buttons(down, PAD_LAYOUT_XBOX);
    assert(b & 1ull << B_FPCAM);
    assert((b & ~INPUT_HOST_BITS) == 1ull << B_MINUS);   // the default Minus too, until the menu moves it
    // a menu edit that leaves every game row at its default keeps the camera's button (the reset to the layout's
    // default tables wiped it)
    InputMap m = input_map;
    input_map_set_pad(&m, B_A, PAD_LAYOUT_XBOX, PAD_SOUTH);   // A on its own default button
    int n = input_map_pads_of(&m, B_FPCAM, PAD_LAYOUT_XBOX, p, 8);
    printf("fpcam pads after a game row was set to its default: %d\n", n);
    assert(n == 1 && p[0] == PAD_BACK);
    // the stick directions stay sticks
    input_map_reset();
    assert(input_map_bind("LSTICK_UP", "pad:north") == 0);
    assert(input_pad_bindable(B_FPCAM) && input_pad_bindable(B_MUTE) && !input_pad_bindable(B_SL_UP));
    // the shake action (#1203) takes a key and a pad button, and both report its bit, which input.c takes out
    assert(input_map_bind("SHAKE", "key:g, pad:rstick"));
    uint8_t keys[KEY_COUNT] = {0};
    keys[KEY_G] = 1;
    assert(input_map_buttons(keys) == INPUT_SHAKE_BIT);
    uint8_t pads[PAD_COUNT] = {0};
    pads[PAD_RSTICK] = 1;
    assert(input_map_pad_buttons(pads, PAD_LAYOUT_XBOX) & INPUT_SHAKE_BIT);
    assert(!(INPUT_SHAKE_BIT & INPUT_HOST_BITS) && input_pad_bindable(B_SHAKE));
    puts("ok");
    return 0;
}
"""


def test_host_actions_take_gamepad_buttons(tmp_path: Path) -> None:
    cuts = {**STUBS, "input_map.c": SOURCE.read_text(encoding="utf-8")}
    for h in HEADERS:
        cuts[Path(h).name] = (ROOT / h).read_text(encoding="utf-8")
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("ok")


def test_every_action_has_its_bind_row_in_cfg() -> None:
    """Each action's bind_ line is a setting of cfg.c: without its row mkw.ini logs it as an unknown key (bind_mute and
    bind_fpcam had none)."""
    names = re.search(r"action_names\[ACTION_COUNT\] = \{(.*?)\};", SOURCE.read_text(encoding="utf-8"), re.S)
    assert names
    cfg = (ROOT / "runtime/core/base/cfg.c").read_text(encoding="utf-8")
    missing = [n for n in re.findall(r'"([A-Z_]+)"', names.group(1)) if f'KS("BIND_{n}", "input")' not in cfg]
    assert not missing, missing
