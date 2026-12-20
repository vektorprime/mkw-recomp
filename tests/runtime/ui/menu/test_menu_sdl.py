"""The keys that open and close the in-game menu in runtime/ui/menu/menu_sdl.cpp (toggles_menu), cut from the real
source and built as C++ without SDL or ImGui: F1 always; Esc only while the menu does not take the keys (with it open,
Esc goes back inside the menu) and only while MKW_MENU_ESC is on, so a front end that quits the game with Esc
(LaunchBox) no longer flashes the menu open (discussion #1286); a held key's repeats toggle nothing.

Usage: uv run pytest tests/runtime/ui/menu/test_menu_sdl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/menu/menu_sdl.cpp"

HARNESS = r"""
#include <assert.h>
#include <stdio.h>

enum SDL_Scancode { SDL_SCANCODE_A = 4, SDL_SCANCODE_ESCAPE = 41, SDL_SCANCODE_F1 = 58 };

#include "piece.inc"

int main() {
    // F1: opens and closes, whatever the Esc setting and whether the menu has the keys
    assert(toggles_menu(SDL_SCANCODE_F1, false, false, true) && toggles_menu(SDL_SCANCODE_F1, false, true, false));
    // Esc with the menu closed: opens it only while the setting is on (#1286)
    assert(toggles_menu(SDL_SCANCODE_ESCAPE, false, false, true));
    assert(!toggles_menu(SDL_SCANCODE_ESCAPE, false, false, false));
    // Esc with the menu open goes to the menu, not here
    assert(!toggles_menu(SDL_SCANCODE_ESCAPE, false, true, true));
    // a held key's repeats and other keys toggle nothing
    assert(!toggles_menu(SDL_SCANCODE_F1, true, false, true) && !toggles_menu(SDL_SCANCODE_A, false, false, true));
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"piece.inc": srccut.function(SOURCE, "static bool toggles_menu(")}
    return srccut.build(tmp_path_factory.mktemp("menu_sdl"), HARNESS, cuts,
                        flags=("-x", "c++", "-std=c++17", "-Wall", "-Werror"))  # fmt: skip


def test_menu_keys(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
