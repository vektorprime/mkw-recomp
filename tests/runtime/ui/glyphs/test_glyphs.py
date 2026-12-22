"""The game's button sheet kept as drawn (runtime/ui/glyphs/glyphs.c glyphs_apply), cut from the source over a made-up
sheet, with the drawing stubbed and counted:

- the sheet uploaded again with the same icons (its image was evicted) comes out as the first time without drawing a
  cell: drawing them took ~45 ms of the replay thread, twice a race (cp1, 22/12/2026);
- other bindings draw it again, from the game's own picture;
- another 1024x1024 texture stays as it is, before and after the sheet is known;
- a picture drawn while the device changed is not kept.

Usage: uv run pytest tests/runtime/ui/glyphs/test_glyphs.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/glyphs/glyphs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FMT_RGBA8 0x25
#define FMT_RGBA8_SRGB 0x38
#define SHEET 1024
#define CELL 104
#define PITCH 105
static uint64_t sheet_hash;
#define SHEET_HASH_100 1ull
#define SHEET_HASH_180 sheet_hash

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static int held;
static void plat_mutex_lock(PlatMutex *m) { (void)m; if (held++) printf("locked twice\n"); }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; held--; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static void rt_log(const char *f, ...) { (void)f; }

typedef struct { int size; } GlyphCanvas;
typedef struct { float cx, cy, s, w; } GlyphBox;
typedef struct { float body[3], mark[3], outline_col[3], outline_alpha; int outline; } GlyphLook;
typedef struct { int m; } InputMap;
typedef struct { int k; } Meaning;
static const Meaning k_cells[40];
static InputMap g_map;
static uint32_t gen = 7;   // the icons to draw
static int bump;           // the device changes while the sheet is drawn
static int composed;       // cells drawn
static uint32_t glyphs_generation(void) { return gen; }
static int glyphs_kind(void) { return 1; }
static void input_map_snapshot(InputMap *m) { m->m = 0; }
static void glyph_font_set(const unsigned char *f) { (void)f; }
static const unsigned char *menu_look_font_data(void) { return NULL; }
static int draw_cell(GlyphCanvas *c, GlyphBox b, Meaning m, int kind, const InputMap *map) {
    (void)c, (void)b, (void)m, (void)kind, (void)map;
    return 1;
}
static void glyph_compose(const GlyphCanvas *c, uint8_t *rgba, size_t row, const GlyphLook *l) {
    (void)c, (void)l;
    composed++;
    for (int y = 0; y < CELL; y++) memset(rgba + y * row, (int)gen, CELL * 4);
    if (bump) bump = 0, gen++;
}

#include "glyphs.inc"

#define ROW (SHEET * 4 + 64)   // rows further apart than their bytes, as staging may have them
static uint8_t sheet[SHEET * SHEET * 4], up[SHEET * ROW], first[SHEET * ROW], other[SHEET * ROW];

static int upload(const char *what) {   // the game's storage again, then the check
    for (int y = 0; y < SHEET; y++) memcpy(up + y * ROW, sheet + y * SHEET * 4, SHEET * 4);
    composed = 0;
    int r = glyphs_apply(0x1000, FMT_RGBA8_SRGB, SHEET, SHEET, up, ROW);
    printf("%s: %d, %s, %s\n", what, r, composed ? "drawn" : "kept",
           !memcmp(up, first, sizeof up) ? "as the first" : "different");
    return r;
}

static void foreign(const char *what) {
    memset(other, 9, sizeof other);
    other[5] = 3;
    static uint8_t was[sizeof other];
    memcpy(was, other, sizeof other);
    composed = 0;
    int r = glyphs_apply(0x2000, FMT_RGBA8, SHEET, SHEET, other, ROW);
    printf("%s: %d, %s\n", what, r, !composed && !memcmp(was, other, sizeof other) ? "untouched" : "changed");
}

int main(void) {
    for (size_t i = 0; i < sizeof sheet; i++) sheet[i] = (uint8_t)(i * 31 % 251) | 0xc9;   // opaque: every cell has a box
    sheet_hash = fnv1a(sheet, sizeof sheet, 0xcbf29ce484222325ull);
    foreign("another texture before");
    for (int y = 0; y < SHEET; y++) memcpy(first + y * ROW, sheet + y * SHEET * 4, SHEET * 4);
    upload("first");
    memcpy(first, up, sizeof up);
    upload("again");
    foreign("another texture after");
    gen = 8;
    upload("other bindings");
    gen = 7;
    upload("back");
    gen = 20, bump = 1;
    upload("device changed while drawing");
    gen = 20;
    upload("after it");
    return held;
}
"""


def test_the_sheet_is_drawn_once_per_icons(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = srccut.function(SOURCE, "static uint64_t fnv1a(") + srccut.function(SOURCE, "static void dump(")
    exe = srccut.build(tmp_path, HARNESS, {"glyphs.inc": cut + text[text.index("static uint8_t *g_orig;") :]})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout
    assert r.stdout.splitlines() == [
        "another texture before: 0, untouched",
        "first: 1, drawn, different",
        "again: 1, kept, as the first",
        "another texture after: 0, untouched",
        "other bindings: 1, drawn, different",
        "back: 1, drawn, as the first",
        "device changed while drawing: 1, drawn, different",
        "after it: 1, drawn, different",
    ]
