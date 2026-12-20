"""The target history of runtime/gfx/vk/exec/vk_exec_rt.c (tfr_note, tfr_recent), cut from the source: whether a
draw's target was rendered recently enough that skipping the draw while its pipeline builds costs nothing.

- a pass that renders one layer per frame in turn (12 layers: each once in 12 frames) is recent, not a one-shot draw
  whose frame waits for its pipeline (c18ae203: 35-97 ms waits in free roam on an RTX 5070 Ti).
- a target last rendered more than 16 frames ago, or never, is not; nor is one rendered only in this frame.
- per subresource: another layer of the same image does not count.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_rt.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_rt.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void *VkImage;
#define VK_NULL_HANDLE NULL
typedef struct { VkImage image; uint32_t level, base_layer; } VkExecTarget;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }

#include "tfr.inc"

// a fixed handle: the slots the 12 layers hash to do not depend on where the program loads (none collide)
#define IMG ((VkImage)(uintptr_t)0x7f3a12345000ull)

int main(int argc, char **argv) {
    const char *s = argv[1];
    VkExecTarget layer[12];
    for (int i = 0; i < 12; i++) layer[i] = (VkExecTarget){IMG, 0, (uint32_t)i};
    if (!strcmp(s, "rotate")) {   // 12 layers, one a frame, for 60 frames; then is layer 0 recent at frame 61?
        for (uint64_t f = 1; f <= 60; f++) tfr_note(&layer[(f - 1) % 12], f);
        printf("%d %d\n", tfr_recent(&layer[0], 61), tfr_recent(&layer[0], 49 + 1));
    }
    if (!strcmp(s, "gap")) {      // rendered at frame 10; asked at 11, 26, 27 and 200
        tfr_note(&layer[0], 10);
        printf("%d %d %d %d\n", tfr_recent(&layer[0], 11), tfr_recent(&layer[0], 26), tfr_recent(&layer[0], 27),
               tfr_recent(&layer[0], 200));
    }
    if (!strcmp(s, "same")) {     // never before, noted in this frame: not recent; rendered at 5 and now at 8: recent
        tfr_note(&layer[3], 8);
        int first = tfr_recent(&layer[3], 8);
        tfr_note(&layer[4], 5), tfr_note(&layer[4], 8);
        printf("%d %d %d\n", first, tfr_recent(&layer[4], 8), tfr_recent(&layer[5], 9));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"tfr.inc": srccut.between(SOURCE, "#define RECENT_FRAMES", "int vk_exec_targets_recent(")}
    return srccut.build(tmp_path_factory.mktemp("rt"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, case: str) -> list[int]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


def test_a_layer_rendered_in_turn_is_recent(exe: Path) -> None:
    assert out(exe, "rotate") == [1, 1]  # last rendered 12 frames before (c18ae203)


def test_older_than_16_frames_is_a_one_shot(exe: Path) -> None:
    assert out(exe, "gap") == [1, 1, 0, 0]


def test_this_frame_alone_or_another_layer_is_not_recent(exe: Path) -> None:
    assert out(exe, "same") == [0, 1, 0]


RT_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *VkImage;
#define VK_NULL_HANDLE NULL
typedef uint32_t VkImageUsageFlags, VkImageAspectFlags, VkFormatFeatureFlags;
typedef enum {
    VK_FORMAT_UNDEFINED = 0,
    VK_FORMAT_R8_UNORM = 9,
    VK_FORMAT_R8_SRGB = 15,
    VK_FORMAT_R8G8_UNORM = 16,
    VK_FORMAT_R8G8_SRGB = 22,
    VK_FORMAT_R8G8B8A8_UNORM = 37,
    VK_FORMAT_R8G8B8A8_SRGB = 43,
    VK_FORMAT_B8G8R8A8_UNORM = 44,
    VK_FORMAT_B8G8R8A8_SRGB = 50,
    VK_FORMAT_A8B8G8R8_UNORM_PACK32 = 51,
    VK_FORMAT_A8B8G8R8_SRGB_PACK32 = 57,
} VkFormat;
typedef enum { VK_IMAGE_TYPE_1D, VK_IMAGE_TYPE_2D, VK_IMAGE_TYPE_3D } VkImageType;
typedef enum { VK_IMAGE_VIEW_TYPE_2D, VK_IMAGE_VIEW_TYPE_2D_ARRAY } VkImageViewType;
enum {
    VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 16,
    VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT = 32,
    VK_IMAGE_ASPECT_COLOR_BIT = 1,
    VK_IMAGE_ASPECT_DEPTH_BIT = 2,
    VK_IMAGE_ASPECT_STENCIL_BIT = 4,
    VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT = 128,
};
enum { W_LEVEL, W_LAYER, W_BLOCK_VIEW, W_BLOCK_LAYERS, W_VIEW_FORMAT };
typedef struct { VkFormatFeatureFlags optimalTilingFeatures; } VkFormatProperties;
typedef struct { void *phys; } VkCtx;
typedef struct {
    VkImage image;
    VkFormat format;
    VkImageType type;
    VkImageUsageFlags usage;
    VkImageAspectFlags aspect;
    uint32_t width, height, depth, levels, layers, samples;
    uint8_t drop, block_views, block_ca_skipped;
} VkTexImage;
typedef struct { int format, target; uint32_t width, height; } nvn_texdesc;
typedef struct { nvn_texdesc d; } tex_t;
typedef struct {
    uint8_t set_levels, set_layers, set_format;
    uint32_t base_level, min_layer, nlayers;
    int format;
} view_t;
typedef struct {
    const tex_t *tex;
    const VkTexImage *img;
    VkImage image;
    VkFormat format;
    VkImageViewType view_type;
    VkImageAspectFlags aspect;
    uint32_t level, base_layer, layers, width, height, samples;
    int32_t nvn_format;
    uint8_t is3d, blocks;
} VkExecTarget;
typedef struct { VkFormat vk, ideal; uint8_t depth, stencil; } TexVkFormat;

static VkCtx g_ctx;
static VkCtx *vk_ctx(void) { return &g_ctx; }
static void rt_log(const char *f, ...) { (void)f; }
#define exec_warn_once(w, ...) printf("warn %d\n", (w))
static void vkGetPhysicalDeviceFormatProperties(void *p, VkFormat f, VkFormatProperties *o) {
    (void)p;
    o->optimalTilingFeatures = (f == VK_FORMAT_R8G8B8A8_UNORM || f == VK_FORMAT_R8G8B8A8_SRGB)
                                   ? VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT : 0;
}
static int tex_vk_format(int nvn_fmt, TexVkFormat *o) {
    memset(o, 0, sizeof *o);
    if (nvn_fmt == 0x25) { o->vk = o->ideal = VK_FORMAT_R8G8B8A8_UNORM; return 1; }
    if (nvn_fmt == 0x38) { o->vk = o->ideal = VK_FORMAT_R8G8B8A8_SRGB; return 1; }
    return 0;
}
static int nvn_fmt_bpb(int nvn_fmt, int *bw, int *bh) {
    *bw = *bh = 1;
    return (nvn_fmt == 0x25 || nvn_fmt == 0x38) ? 4 : 0;
}
static VkTexImage g_img;
static const VkTexImage *vk_texture_get(const tex_t *t) { (void)t; return &g_img; }

#include "twin.inc"
#include "rt.inc"

int main(int argc, char **argv) {
    (void)argc;
    g_img = (VkTexImage){
        .image = (VkImage)1,
        .format = (VkFormat)atoi(argv[1]),
        .type = VK_IMAGE_TYPE_2D,
        .usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT,
        .aspect = VK_IMAGE_ASPECT_COLOR_BIT,
        .width = 640, .height = 360, .depth = 1, .levels = 10, .layers = 1, .samples = 1,
    };
    tex_t t = {.d = {.format = (int)strtol(argv[2], NULL, 0), .target = 1, .width = 640, .height = 360}};
    view_t v = {0};
    int hv = atoi(argv[3]);
    if (hv) v.set_format = 1, v.format = (int)strtol(argv[4], NULL, 0);
    VkExecTarget o;
    resolve_target(&t, &v, hv, 0, &o);
    printf("vk %d nvn %#x\n", (int)o.format, (unsigned)o.nvn_format);
    return 0;
}
"""


@pytest.fixture(scope="module")
def rt_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    img_src = ROOT / "runtime/gfx/vk/tex/vk_tex_image.c"
    cuts = {
        "twin.inc": srccut.function(img_src, "VkFormat vk_srgb_twin("),
        "rt.inc": (
            srccut.function(SOURCE, "static uint32_t level_extent(")
            + srccut.function(SOURCE, "static int view_format(")
            + srccut.function(SOURCE, "static void resolve_target(")
        ),
    }
    return srccut.build(
        tmp_path_factory.mktemp("rt_resolve"), RT_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror")
    )


@pytest.mark.parametrize(
    ("img_fmt", "tex_fmt", "has_v", "view_fmt", "want"),
    [
        # MovieRenderer (0x25 RGBA8) rendering into a shared RGBA8_SRGB (43) image uses UNORM (37)
        ("43", "0x25", "0", "0", "vk 37 nvn 0x25"),
        # Fade / mipmap pass (0x38 RGBA8_SRGB) rendering into a shared RGBA8_UNORM (37) image uses SRGB (43)
        ("37", "0x38", "0", "0", "vk 43 nvn 0x38"),
        # Explicit view repeating the descriptor's own format (0x38) over a UNORM image still uses SRGB (43)
        ("37", "0x38", "1", "0x38", "vk 43 nvn 0x38"),
        # Explicit view overriding 0x38 -> 0x25 over an SRGB image uses UNORM (37)
        ("43", "0x38", "1", "0x25", "vk 37 nvn 0x25"),
    ],
)
def test_resolve_target_uses_descriptors_srgb_or_unorm_twin(
    rt_exe: Path, img_fmt: str, tex_fmt: str, has_v: str, view_fmt: str, want: str
) -> None:
    r = srccut.run(rt_exe, img_fmt, tex_fmt, has_v, view_fmt)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == want
