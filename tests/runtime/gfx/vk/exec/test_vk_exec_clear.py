"""The layered depth clears of runtime/gfx/vk/exec/vk_exec_clear.c (dc_layered, MKW_DEPTH_CLEAR_ALL), cut from the
real source with the real ExecDC state of vk_exec_internal.h, over a model of the shadow targets:

- the first clear of one layer of a layered depth image clears every layer; the next layers' clears to the same
  value are skipped while nothing wrote them since; another value, the stencil, a level or layer count out of range
  or a depth other than 0 or 1 go the usual way.
- pending layers dropped (a copy, a new submission) in the middle of a sequence: the next layer is cleared alone, not
  every layer again (tclose1, tclose4, 08/11/2026: that wiped the layers drawn before it, the kart's shadow missing for
  a frame); a layer cleared again starts a new sequence. Each image keeps its own sequence, the 4 most recent.
- an image an earlier MKW_REPLAY_PAR chunk bound is cleared layer by layer (car shadows flickered, 07/11/2026).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_clear.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_clear.c"
INTERNAL = ROOT / "runtime/gfx/vk/exec/vk_exec_internal.h"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct Img { int id; } *VkImage;
typedef void *VkCommandBuffer;
typedef uint32_t VkImageAspectFlags;
enum { VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_ASPECT_STENCIL_BIT = 4, VK_IMAGE_LAYOUT_GENERAL = 1, VK_CRUMB_OP = 1 };
typedef struct { float depth; uint32_t stencil; } VkClearDepthStencilValue;
typedef struct { VkImageAspectFlags aspectMask; uint32_t baseMipLevel, levelCount, baseArrayLayer, layerCount; } VkImageSubresourceRange;
typedef struct { uint32_t levels, layers; int bound; } ImgInfo;
typedef struct { ImgInfo *img; VkImage image; uint32_t layers, base_layer, width, height; void *tex; } VkExecTarget;
typedef struct { VkCommandBuffer cb; uint64_t recorded; } VkExec;
#define EXEC_SHARED
static uint64_t vk_exec_presented;
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("  log ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return 1; }
#define RT_KNOB_ON(m) (m)
static void vk_exec_barrier(VkExec *ex) { (void)ex; }
static uint32_t vk_crumb_op(VkCommandBuffer cb, const char *w, uint32_t a, uint32_t b) { (void)cb, (void)w, (void)a, (void)b; return 0; }
static void vk_crumb_end(VkCommandBuffer cb, int k, uint32_t c) { (void)cb, (void)k, (void)c; }
static void vkCmdClearDepthStencilImage(VkCommandBuffer cb, VkImage img, int layout, const VkClearDepthStencilValue *v,
                                        uint32_t n, const VkImageSubresourceRange *r) {
    (void)cb, (void)layout, (void)n;
    printf("  clear image %d layers %u+%u to %g\n", img->id, r->baseArrayLayer, r->layerCount, v->depth);
}
static void ph_cleared(VkExec *ex, VkImage i, uint32_t l, uint32_t a, uint32_t n, int b) { (void)ex, (void)i, (void)l, (void)a, (void)n, (void)b; }
static void vk_texture_gpu_written(void *t) { (void)t; }

#include "dc_state.inc"
_Thread_local ExecDC DC;
uint64_t dc_cnt[4];

#include "dc.inc"

static struct Img imgs[6] = {{0}, {1}, {2}, {3}, {4}, {5}};
static ImgInfo info3 = {1, 3, 0}, info1 = {1, 1, 0}, info_mip = {2, 3, 0};

// clear IMAGE LAYER [DEPTH] [aspect]: one clear of one layer through dc_layered; else the usual way, as clear_ds does
static void clear(int image, uint32_t layer, float depth, VkImageAspectFlags asp, ImgInfo *inf) {
    VkExec ex = {0};
    VkExecTarget t = {inf, &imgs[image], 1, layer, 3072, 3072, NULL};
    VkClearDepthStencilValue v = {depth, 0};
    printf("clear %d.%u to %g\n", image, layer, depth);
    if (!dc_layered(&ex, &t, asp, &v)) printf("  clear image %d layer %u alone\n", image, layer);
}

int main(int argc, char **argv) {
    const char *w = argv[1];
    (void)argc;
    if (!strcmp(w, "sequence")) {   // the shadow cascades: layers 0, 1, 2 each frame
        for (int f = 0; f < 2; f++)
            for (uint32_t l = 0; l < 3; l++) clear(1, l, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
    } else if (!strcmp(w, "dropped")) {   // a copy between two layers' clears drops the pending ones
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(1, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        dc_drop("a copy");
        clear(1, 2, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // the next frame: a new sequence
    } else if (!strcmp(w, "others")) {
        clear(1, 0, 0.5f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // not 0 or 1
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT | VK_IMAGE_ASPECT_STENCIL_BIT, &info3);
        clear(2, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info1);   // one layer
        clear(3, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info_mip);   // mip levels
        clear(1, 0, 0.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(1, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // another value: not the pending clear
    } else if (!strcmp(w, "interleaved")) {   // two images taking turns keep their own sequences
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(2, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(1, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // image 2's clear took the pending ones
        clear(2, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
    } else if (!strcmp(w, "apart")) {   // image 2's sequence starts at layer 1: image 1's goes on at its own
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(2, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(1, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
    } else if (!strcmp(w, "recycled")) {   // five images: the oldest sequence is forgotten
        for (int i = 1; i <= 5; i++) clear(i, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(2, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // kept: alone
        clear(1, 1, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);   // forgotten: every layer
    } else if (!strcmp(w, "chunk")) {   // an earlier chunk bound image 1
        static VkImage seen[1];
        seen[0] = &imgs[1], DC.seen = seen, DC.nseen = 1;
        clear(1, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        clear(2, 0, 1.0f, VK_IMAGE_ASPECT_DEPTH_BIT, &info3);
        printf("by layer %llu\n", (unsigned long long)dc_cnt[3]);
    }
    printf("skipped %llu ahead %llu\n", (unsigned long long)dc_cnt[1], (unsigned long long)dc_cnt[2]);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(INTERNAL, "typedef struct {   // MKW_DEPTH_CLEAR_ALL", "extern _Thread_local ExecDC DC")
    state += "extern _Thread_local ExecDC DC;\nextern uint64_t dc_cnt[4];\n"
    state += srccut.function(INTERNAL, "static inline void dc_drop(") + srccut.function(
        INTERNAL, "static inline int dc_seen("
    )
    dc = srccut.between(SOURCE, "int dc_mode = -1;", "void clear_ds(")
    return srccut.build(tmp_path_factory.mktemp("dc"), HARNESS, {"dc_state.inc": state, "dc.inc": dc})


def run(exe: Path, what: str) -> list[str]:
    r = srccut.run(exe, what)
    assert r.returncode == 0, r.stderr
    return [line for line in r.stdout.splitlines() if not line.startswith("  log")]


def test_a_sequence_clears_every_layer_once(exe: Path) -> None:
    out = run(exe, "sequence")
    assert out == [
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1", "clear 1.1 to 1", "clear 1.2 to 1",
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1", "clear 1.1 to 1", "clear 1.2 to 1",
        "skipped 4 ahead 2",
    ]  # fmt: skip


def test_dropped_pending_layers_clear_the_next_one_alone(exe: Path) -> None:
    r = srccut.run(exe, "dropped")
    assert "in the middle of a sequence (layers 0x3 cleared, pending dropped by a copy): this layer only" in r.stdout
    assert run(exe, "dropped") == [
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1",
        "clear 1.1 to 1",
        "clear 1.2 to 1", "  clear image 1 layer 2 alone",  # tclose1: not every layer, wiping layers 0 and 1
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1",
        "skipped 1 ahead 2",
    ]  # fmt: skip


def test_other_clears_go_the_usual_way(exe: Path) -> None:
    assert run(exe, "others") == [
        "clear 1.0 to 0.5", "  clear image 1 layer 0 alone",
        "clear 1.0 to 1", "  clear image 1 layer 0 alone",
        "clear 2.0 to 1", "  clear image 2 layer 0 alone",
        "clear 3.0 to 1", "  clear image 3 layer 0 alone",
        "clear 1.0 to 0", "  clear image 1 layers 0+3 to 0",
        "clear 1.1 to 1", "  clear image 1 layer 1 alone",
        "skipped 0 ahead 1",
    ]  # fmt: skip


def test_each_image_keeps_its_sequence(exe: Path) -> None:
    assert run(exe, "interleaved") == [
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1",
        "clear 2.0 to 1", "  clear image 2 layers 0+3 to 1",
        "clear 1.1 to 1", "  clear image 1 layer 1 alone",
        "clear 2.1 to 1",
        "skipped 1 ahead 2",
    ]  # fmt: skip


def test_sequences_apart(exe: Path) -> None:
    assert run(exe, "apart") == [
        "clear 1.0 to 1", "  clear image 1 layers 0+3 to 1",
        "clear 2.1 to 1", "  clear image 2 layers 0+3 to 1",
        "clear 1.1 to 1", "  clear image 1 layer 1 alone",  # its own sequence holds layer 0 only
        "skipped 0 ahead 2",
    ]  # fmt: skip


def test_four_sequences_kept(exe: Path) -> None:
    out = run(exe, "recycled")
    assert out[-5:] == [
        "clear 2.1 to 1", "  clear image 2 layer 1 alone",
        "clear 1.1 to 1", "  clear image 1 layers 0+3 to 1",
        "skipped 0 ahead 6",
    ]  # fmt: skip


def test_an_image_an_earlier_chunk_bound_clears_by_layer(exe: Path) -> None:
    assert run(exe, "chunk") == [
        "clear 1.0 to 1", "  clear image 1 layer 0 alone",
        "clear 2.0 to 1", "  clear image 2 layers 0+3 to 1",
        "by layer 1", "skipped 0 ahead 1",
    ]  # fmt: skip


WHOLE_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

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
    VK_FORMAT_R32_UINT = 98,
} VkFormat;
typedef struct { int x, y, w, h; } p_scissor;
typedef struct { VkFormat format; } VkTexImage;
typedef struct {
    const VkTexImage *img;
    VkFormat format;
    uint32_t width, height;
    uint8_t is3d, blocks;
} VkExecTarget;
typedef struct {
    int in_pass, has_scissor;
    uint32_t pass_w, pass_h;
    p_scissor scissor;
} VkExec;

#include "twin.inc"
#include "whole.inc"

int main(int argc, char **argv) {
    (void)argc;
    VkTexImage img = {.format = (VkFormat)atoi(argv[1])};
    VkExecTarget t = {.img = &img, .format = (VkFormat)atoi(argv[2]), .width = 640, .height = 360};
    VkExec ex = {.pass_w = 640, .pass_h = 360};
    printf("%d\n", whole_target(&ex, &t));
    return 0;
}
"""


@pytest.fixture(scope="module")
def whole_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    img_src = ROOT / "runtime/gfx/vk/tex/vk_tex_image.c"
    cuts = {
        "twin.inc": srccut.function(img_src, "VkFormat vk_srgb_twin("),
        "whole.inc": srccut.function(SOURCE, "static int whole_target("),
    }
    return srccut.build(
        tmp_path_factory.mktemp("whole_clear"), WHOLE_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror")
    )


def test_whole_target_falls_back_to_pass_only_for_srgb_twin_views(whole_exe: Path) -> None:
    assert srccut.run(whole_exe, "37", "37").stdout.strip() == "1"
    assert srccut.run(whole_exe, "37", "43").stdout.strip() == "0"
    assert srccut.run(whole_exe, "43", "37").stdout.strip() == "0"
    # Non-twin views (e.g. R32_UINT texel view) and formats without a twin stay on the whole-image clear path
    assert srccut.run(whole_exe, "37", "98").stdout.strip() == "1"
    assert srccut.run(whole_exe, "98", "0").stdout.strip() == "1"
