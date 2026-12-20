"""Regression tests for #197: shared UI projections fitted before all readers, per player viewport.

Compile production hooks against authored DrawInfo and rendering layer fixtures; no game or GPU needed.
"""

import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_patches_aspect import LIBM, ROOT, function

sys.path.insert(0, str(ROOT / "recomp"))
import patches  # noqa: E402


# The patches file of each version with the set, its patch page and its DrawInfo projection copy (#561: 1.9.0 had none).
VERSIONS = [("180", 0x37F0000, 0x2F47F0), ("190", 0x3820000, 0x324BB0)]


@pytest.mark.parametrize("number,page,copy", VERSIONS)
def test_projection_writers_are_guarded_and_use_an_unreserved_host_slot(number, page, copy):
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    host = int(re.search(r"#define UI_SET_HOST (0x[0-9a-f]+)", source)[1], 16)
    for path in (ROOT / "runtime").rglob("*.c"):
        if path.name == "patches.c":
            continue
        assert not re.search(rf"#define \w+_HOST 0x{host:x}\b", path.read_text(encoding="utf-8"))
    table = patches.load(
        ROOT / f"recomp/patches-mkw-{number}.txt",
        [
            ("main", 0, page),
            ("subsdk0", 0x5000000, 0),
            ("subsdk1", 0x6000000, 0),
            ("sdk", 0x7000000, 0),
        ],
    )
    index = next(i for i, row in enumerate(table.sets) if row[0] == "uiproj")
    sites = {at: row for at, row in table.sites["main"].items() if row[0] == index}
    assert len(sites) == 9
    for at, (_, replacement, guard) in sites.items():
        assert guard >> 26 == 0x25
        assert patches.branch_target(guard ^ 0x80000000, at) == copy
        assert len(replacement) == 1 and replacement[0] >> 26 == 0x25
        assert patches.branch_target(replacement[0] ^ 0x80000000, at) == table.page + host
        module = SimpleNamespace(base=0, in_text=lambda _: True, word=lambda _, w=guard: w)
        one = patches.Table(table.sets, {"main": {at: sites[at]}})
        patches.check(one, module, "main")
        module.word = lambda _: 0
        with pytest.raises(patches.PatchError):
            patches.check(one, module, "main")


@pytest.fixture(scope="module")
def projection(tmp_path_factory):
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    code = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cpu/cpu.h"
static float aspect_scale, aspect_out;
static int ui_projection_early = 1, full;
static uint64_t split_at = 2;
static unsigned char info[0x440], layer[0x20], render[0x50];
static struct { uint64_t ui_renderer_vtable; } version = {0x36b1340};
#define rt_version() (&version)
static uint64_t rt_main_addr(uint64_t p) { return p; }
static uint64_t frame_step_ticks(void) { return 1; }
static int ov_movie_playing(void) { return 0; }
static int seqwatch_probe(void) { return 0; }
static void rt_log(const char *f, ...) { (void)f; }
static int pane_readable(uint64_t p, size_t n) {
    unsigned char *bases[] = {info, layer, render};
    size_t sizes[] = {sizeof info, sizeof layer, sizeof render};
    for (int i = 0; i < 3; i++) {
        uintptr_t base = (uintptr_t)bases[i];
        if (p >= base && p - base <= sizes[i] && n <= sizes[i] - (p - base)) return 1;
    }
    return 0;
}
static int ui_full_screen(const Cpu *c, float *tx) { (void)c; *tx = -369; return full == 2 ? 1 : full; }
static int ui_tall_backdrop(const Cpu *c) { (void)c; return 0; }
static int ui_mask_mark(uint64_t p, int add) { (void)p; (void)add; return 0; }
static int ui_map_content(const Cpu *c) { (void)c; return full == 2; }
"""
    code += "\n".join(
        function(source, name)
        for name in (
            "is_16x9",
            "aspect_ui_fit",
            "ui_viewport_rect",
            "ui_viewport_scale",
            "host_ui_set",
            "host_ui_proj",
            "host_ui_rows",
            "host_ui_rows2",
        )
    )
    code += r"""
int main(int argc, char **argv) {
    if (argc != 8) return 2;
    aspect_scale = strtof(argv[1], 0); aspect_out = aspect_scale * (16.0f / 9);
    float rect[4] = {strtof(argv[2], 0), strtof(argv[3], 0), strtof(argv[4], 0), strtof(argv[5], 0)};
    memcpy(render + 0x30, rect, sizeof rect);
    *(uint64_t *)info = atoi(argv[6]) ? version.ui_renderer_vtable : 0;
    *(uint64_t *)(info + 0x3f0) = (uint64_t)(uintptr_t)layer;
    *(uint64_t *)(layer + 0x18) = (uint64_t)(uintptr_t)render;
    full = atoi(argv[7]);
    float src[16] = {1,0,0,0, 0,16.0f/9,0,0, 0,0,-1,0, 0,0,-1,1}, original[16], out[16];
    memcpy(original, src, sizeof src);
    Cpu c = {0}; c.x[0] = (uint64_t)(uintptr_t)info; c.x[1] = (uint64_t)(uintptr_t)src;
    host_ui_set(&c);
    float first[16]; memcpy(first, info + 0x10, sizeof first);
    // Rewriting from the same source each frame and reading the getter many times must not compound the fit.
    for (int i = 0; i < 1000; i++) {
        c.x[1] = (uint64_t)(uintptr_t)src; host_ui_set(&c);
        c.x[1] = (uint64_t)(uintptr_t)out; host_ui_proj(&c);
    }
    if (memcmp(first, info + 0x10, sizeof first) || memcmp(original, src, sizeof src)) return 3;
    c.x[20] = c.x[21] = (uint64_t)(uintptr_t)info;
    host_ui_rows(&c);
    float rows[8]; memcpy(rows, &c.v[2], 16); memcpy(rows + 4, &c.v[3], 16);
    host_ui_rows2(&c);
    if (memcmp(rows, &c.v[0], 16) || memcmp(rows + 4, &c.v[4], 16) || memcmp(rows, first, 32)) return 4;
    printf("%.9g %.9g %.9g %.9g %.9g\n", first[0], first[5], out[0], out[5], out[3]);
}
"""
    folder = tmp_path_factory.mktemp("ui-projection")
    (folder / "t.c").write_text(code)
    subprocess.run(
        [
            "clang",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I" + str(ROOT / "runtime"),
            str(folder / "t.c"),
            *LIBM,
            "-o",
            str(folder / "t.exe"),
        ],
        check=True,
    )
    return folder / "t.exe"


@pytest.mark.parametrize(
    "scale,rect,expected",
    [
        (2, (0, 0, 1280, 720), (0.5, 16 / 9)),  # shared minimap at 32:9
        (2, (0, 0, 640, 720), (1, 16 / 9)),  # player 1: already 16:9
        (2, (640, 0, 1280, 720), (1, 16 / 9)),  # player 2: min/max, not width/height
        (2, (640, 360, 1280, 720), (0.5, 16 / 9)),  # a four-player quarter
        (21 / 16, (0, 0, 640, 720), (1, 21 / 18)),  # a two-player half at 21:9
        (2, (0, 0, 0, 720), (0.5, 16 / 9)),  # invalid viewport: full-canvas fallback
        (2, (0, 0, float("nan"), 720), (0.5, 16 / 9)),
    ],
)
def test_all_projection_readers_use_the_player_viewport(projection, scale, rect, expected):
    args = [str(projection), str(scale), *map(str, rect), "1", "0"]
    values = list(map(float, subprocess.check_output(args, text=True).split()))
    assert values == pytest.approx([*expected, *expected, 0])


def test_sdk_drawinfo_without_renderer_fields_uses_the_full_canvas(projection):
    result = subprocess.check_output([str(projection), "2", "0", "0", "640", "720", "0", "0"], text=True)
    assert list(map(float, result.split())) == pytest.approx([0.5, 16 / 9, 0.5, 16 / 9, 0])


@pytest.mark.parametrize("right", [640, 1280])
def test_full_canvas_effects_expand_only_their_draw_copy(projection, right):
    result = subprocess.check_output([str(projection), "2", "0", "0", str(right), "720", "1", "1"], text=True)
    scale = right / 640
    assert list(map(float, result.split())) == pytest.approx([1 / scale, 16 / 9, 1, 16 / 9, 0])


@pytest.mark.parametrize("scale", [21 / 16, 2])
def test_world_map_background_and_markers_share_the_projection(projection, scale):
    base = [str(projection), str(scale), "0", "0", "1280", "720", "1"]
    layers = list(map(float, subprocess.check_output([*base, "2"], text=True).split()))
    markers = list(map(float, subprocess.check_output([*base, "0"], text=True).split()))
    assert layers == pytest.approx(markers)
    assert layers[2] == pytest.approx(1 / scale)
