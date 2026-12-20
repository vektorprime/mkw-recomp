"""The classic Mods page leaves out a mod that is only a theme of the new interface (runtime/ui/launcher/mods.cpp,
theme_only), cut from the source and run on real folders:

- theme.ini or theme.yaml and nothing else: a theme only (turning it on in the classic page did nothing);
- with a romfs/, exefs/ or plugin/ folder, or with what mod.json says it holds (romfs, exefs, plugin, switches, code):
  a mod the game loads, which keeps its row;
- no theme file: a mod like any other.

Usage: uv run pytest tests/runtime/ui/launcher/test_mods.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/mods.cpp"

HARNESS = r"""
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <sys/stat.h>

#define PLAT_PATH_MAX 1024
static int plat_file_exists(const char *p) { struct stat s; return !stat(p, &s) && S_ISREG(s.st_mode); }
static int plat_dir_exists(const char *p) { struct stat s; return !stat(p, &s) && S_ISDIR(s.st_mode); }
struct Mod { int has_romfs, has_exefs, has_plugin, nswitches, code; };

#include "cut.inc"

int main(int argc, char **argv) {   // DIR [romfs|exefs|plugin|switches|code]: what mod.json says it holds
    Mod m = {};
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "romfs")) m.has_romfs = 1;
        if (!strcmp(argv[i], "exefs")) m.has_exefs = 1;
        if (!strcmp(argv[i], "plugin")) m.has_plugin = 1;
        if (!strcmp(argv[i], "switches")) m.nswitches = 1;
        if (!strcmp(argv[i], "code")) m.code = 1;
    }
    printf("%d\n", theme_only(argv[1], &m));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if os.name == "nt":
        pytest.skip("sys/stat.h's S_ISREG and S_ISDIR in the harness: POSIX")
    cut = srccut.function(SOURCE, "static int theme_only(const char *dir, const Mod *m)")
    return srccut.build(tmp_path_factory.mktemp("mods"), HARNESS, {"cut.inc": cut}, flags=("-x", "c++", "-std=c++17"))


def mod(tmp: Path, files: tuple[str, ...] = (), dirs: tuple[str, ...] = ()) -> Path:
    for f in files:
        (tmp / f).write_text("[theme]\n", encoding="utf-8")
    for d in dirs:
        (tmp / d).mkdir()
    return tmp


def theme_only(exe: Path, folder: Path, *held: str) -> str:
    r = srccut.run(exe, str(folder), *held)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize("theme", ["theme.ini", "theme.yaml"])
def test_a_theme_alone_is_left_out(exe: Path, tmp_path: Path, theme: str) -> None:
    assert theme_only(exe, mod(tmp_path, (theme,))) == "1"


@pytest.mark.parametrize("folder", ["romfs", "exefs", "plugin"])
def test_a_theme_with_a_folder_the_game_loads_keeps_its_row(exe: Path, tmp_path: Path, folder: str) -> None:
    assert theme_only(exe, mod(tmp_path, ("theme.ini",), (folder,))) == "0"


@pytest.mark.parametrize("held", ["romfs", "exefs", "plugin", "switches", "code"])
def test_a_theme_whose_mod_json_says_it_holds_more_keeps_its_row(exe: Path, tmp_path: Path, held: str) -> None:
    assert theme_only(exe, mod(tmp_path, ("theme.yaml",)), held) == "0"


def test_no_theme_file_is_a_mod_like_any_other(exe: Path, tmp_path: Path) -> None:
    assert theme_only(exe, mod(tmp_path, ("mod.json",), ("romfs",))) == "0"
    (tmp_path / "empty").mkdir()
    assert theme_only(exe, tmp_path / "empty") == "0"
