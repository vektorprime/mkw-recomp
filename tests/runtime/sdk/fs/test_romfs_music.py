"""The title screen's music in runtime/sdk/fs/romfs_music.c (MKW_TITLE_MUSIC, discussion #790), cut from the real source
and run with stand-ins for the settings, the clock and the log:

- "original" (the default) serves every path as asked;
- "random" serves one of the menu themes in place of the title theme and of its version without the brass opening,
  the same one for the whole start, said once in the log; the title's closing pieces and any other file stay as asked;
- every theme of the pool comes up for some seed.

Usage: uv run pytest tests/runtime/sdk/fs/test_romfs_music.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/romfs_music.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
static const char *setting = "original";
static uint64_t clock_ns = 12345;
static const char *cfg_value(const char *key) { return strcmp(key, "MKW_TITLE_MUSIC") ? "" : setting; }
static uint64_t plat_now_ns(void) { return clock_ns; }
#include "cut.c"

static void ask(const char *path) {
    const char *r = romfs_title_music(path);
    printf("%s -> %s\n", path + sizeof STREAM - 1, r ? r + sizeof STREAM - 1 : "-");
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "pool")) {   // the distinct picks over many seeds
        const char *seen[16];
        int n = 0;
        for (uint64_t s = 0; s < 4096; s++) {
            const char *p = romfs_title_music_pick(s * 1000003u);
            int k = 0;
            while (k < n && seen[k] != p) k++;
            if (k == n) seen[n++] = p;
        }
        printf("%d\n", n);
        return 0;
    }
    ask(STREAM "BGM_Seq_Title.bwav");
    setting = "random";
    ask(STREAM "BGM_Seq_Title.bwav");
    clock_ns = 999999937;   // a later open keeps the start's pick
    ask(STREAM "BGM_Seq_Title_IntroBrassCut.bwav");
    ask(STREAM "BGM_Seq_Title_Outro00.bwav");
    ask("Sound/Resource/Stream/BGM_Seq_Replay.bwav");
    return 0;
}
"""


def build(tmp_path: Path) -> Path:
    cut = "\n".join(
        [
            srccut.between(SOURCE, "#define STREAM", "// The pool's entry for a seed"),
            srccut.function(SOURCE, "const char *romfs_title_music_pick("),
            srccut.function(SOURCE, "const char *romfs_title_music(const char *path)"),
        ]
    )
    return srccut.build(tmp_path, HARNESS, {"cut.c": cut})


def test_random_replaces_both_title_themes_with_one_pick(tmp_path: Path) -> None:
    r = srccut.run(build(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert lines[0] == "BGM_Seq_Title.bwav -> -"   # original: as asked
    log = [s for s in lines if s.startswith("fs: title music:")]
    assert len(log) == 1 and log[0].endswith("(MKW_TITLE_MUSIC=random)")
    asked = [s for s in lines if " -> " in s]
    pick = asked[1].split(" -> ")[1]
    assert pick.startswith("BGM_Seq_") and pick != "-"
    assert asked[2] == f"BGM_Seq_Title_IntroBrassCut.bwav -> {pick}"   # the same theme for the whole start
    assert asked[3] == "BGM_Seq_Title_Outro00.bwav -> -"   # the closing pieces stay the game's
    assert asked[4] == "BGM_Seq_Replay.bwav -> -"   # any other file as asked


def test_every_theme_of_the_pool_comes_up(tmp_path: Path) -> None:
    r = srccut.run(build(tmp_path), "pool")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "5"
