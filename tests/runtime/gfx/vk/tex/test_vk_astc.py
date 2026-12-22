"""Two pieces of the ASTC decoder's recording (runtime/gfx/vk/tex/vk_astc.c), cut from the source with Vulkan stubbed:

- the copy of a region re-encoded as BC7 covers whole 4x4 blocks, or reaches the level's edge, as Vulkan wants of a
  compressed copy (98e8b0a8, VUID-vkCmdCopyBufferToImage-dstImage-00207/00208: MKW writes 1017x107 texels of its ASTC
  terrain arrays into 1024-wide levels); a region without its level's size keeps its own extent.
- vk_astc_release drops the scratch allocator and its once, so a second device (the probes, a restart) gets one of its
  own, not the first device's (6801eb1b, from MKW-THWOMP c4abd89c).

- the direct store writes the levels of a BC image whose size in blocks is level 0's halved; only the others are copied
  (a texture with one such level had all of them copied, 3-5 ms of a frame's new textures).

Which images take the direct store is checked at start on the player's driver: test_vk_astc_check.py.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_astc.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_astc.c"

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-variable"

// Vulkan, VMA and the platform, as far as the cuts reach: an allocator remembers the device it was made for
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint64_t bufferOffset; uint32_t bufferRowLength, bufferImageHeight; VkOffset3D imageOffset; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef struct { uint64_t src; uint32_t w, h, slices, level, layer; VkOffset3D offset; uint32_t lw, lh; } VkAstcRegion;
typedef uintptr_t VkDevice, VkDescriptorSetLayout, VkPipelineLayout, VkPipeline, VkBuffer, VkQueryPool;
typedef struct VmaAlloc *VmaAllocation;
typedef uintptr_t VkPhysicalDevice, VkInstance;
typedef void (*PFN_vkCmdPushDescriptorSetKHR)(void);
typedef struct Vma { VkDevice dev; } *VmaAllocator;
typedef struct { int unused; } VmaVulkanFunctions;
static const VmaVulkanFunctions *vk_vma_functions(void) { return NULL; }
typedef struct { VkPhysicalDevice physicalDevice; VkDevice device; VkInstance instance; uint32_t vulkanApiVersion; const VmaVulkanFunctions *pVulkanFunctions; } VmaAllocatorCreateInfo;
typedef struct { VkPhysicalDevice phys; VkDevice device; VkInstance instance; VmaAllocator vma; } VkCtx;
#define VK_API_VERSION_1_3 0
#define VK_SUCCESS 0
#define VK_NULL_HANDLE 0
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static int vmaCreateAllocator(const VmaAllocatorCreateInfo *ai, VmaAllocator *out) {
    *out = malloc(sizeof **out), (*out)->dev = ai->device;
    return VK_SUCCESS;
}
static void vmaDestroyAllocator(VmaAllocator v) { free(v); }
static void vmaDestroyBuffer(VmaAllocator v, VkBuffer b, VmaAllocation a) { (void)v, (void)b, (void)a; }
static void vkDestroyQueryPool(VkDevice d, VkQueryPool p, const void *a) { (void)d, (void)p, (void)a; }
static void vkDestroyPipeline(VkDevice d, VkPipeline p, const void *a) { (void)d, (void)p, (void)a; }
static void vkDestroyPipelineLayout(VkDevice d, VkPipelineLayout p, const void *a) { (void)d, (void)p, (void)a; }
static void vkDestroyDescriptorSetLayout(VkDevice d, VkDescriptorSetLayout p, const void *a) { (void)d, (void)p, (void)a; }
static void vk_astc_time_summary(void) {}
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
typedef struct { volatile int32_t state; } PlatOnce;
#define PLAT_ONCE_INIT {0}
static void plat_once(PlatOnce *o, void (*fn)(void *), void *arg) {
    if (!o->state) o->state = 1, fn(arg);
}

#include "state.inc"

static void extent(const VkAstcRegion *r, VkBufferImageCopy *out) {
    VkBufferImageCopy copies[1] = {{.imageOffset = r->offset, .imageExtent = {r->w, r->h, r->slices}}}, *k = copies;
    uint32_t ex = (r->w + 3) / 4, ey = (r->h + 3) / 4;
#include "extent.inc"
    *out = copies[0];
}

int main(int argc, char **argv) {
    if (argv[1][0] == 'e') {   // e W H OX OY LW LH: the BC7 copy's extent
        VkAstcRegion r = {0, (uint32_t)atoi(argv[2]), (uint32_t)atoi(argv[3]), 1, 0, 0, {atoi(argv[4]), atoi(argv[5]), 0},
                          (uint32_t)atoi(argv[6]), (uint32_t)atoi(argv[7])};
        VkBufferImageCopy c;
        extent(&r, &c);
        printf("%ux%u\n", c.imageExtent.width, c.imageExtent.height);
    } else if (argv[1][0] == 'f') {   // f W H LEVELS: 1 a level the store writes, 0 one that is copied
        store_w0 = (uint32_t)atoi(argv[2]), store_h0 = (uint32_t)atoi(argv[3]);
        for (int l = 0; l < atoi(argv[4]); l++) printf("%d", store_fits(&(VkAstcRegion){.level = (uint32_t)l}));
        printf("\n");
    } else {   // the scratch allocator's device, on a first device and on a second one after the release
        ctx.device = 1;
        VmaAllocator a = svma();
        printf("%d ", (int)a->dev);
        vk_astc_release();
        ctx.device = 2;
        a = svma();
        printf("%d\n", (int)a->dev);
    }
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = (
        srccut.between(SOURCE, "static PlatMutex g_lock", "static uint64_t n_dispatch")
        + srccut.between(SOURCE, "static PlatMutex t_lock", "static double t_ns_per_tick")
        + srccut.between(SOURCE, "static VmaAllocator svma_;", "// One scratch buffer")
        + srccut.between(SOURCE, "static VkBuffer fx_buf;", "static int fx_tried;")
        + "static int fx_tried;\n"
        + srccut.function(SOURCE, "void vk_astc_release(void)")
        + srccut.between(SOURCE, "static _Thread_local uint32_t store_w0", "void vk_astc_store_next(")
        + srccut.function(SOURCE, "static int store_fits(")
    )
    # the region's lines between the dispatch's buffer layout and the next region
    cut = srccut.between(
        SOURCE, "                // The extent in whole blocks too", "                ob2 += region_out"
    )
    return srccut.build(tmp_path_factory.mktemp("astc"), HARNESS, {"state.inc": state, "extent.inc": cut})


@pytest.mark.parametrize(
    ("region", "says"),
    [
        ((1017, 107, 0, 0, 1024, 1024), "1020x108"),  # 98e8b0a8: whole blocks inside the level
        ((3, 2, 1020, 1020, 1024, 1024), "4x4"),
        ((6, 5, 1016, 0, 1022, 1023), "6x8"),  # up to the edge of a level that is not whole blocks
        ((1017, 107, 0, 0, 0, 0), "1017x107"),  # no level size: the region's own
    ],
)
def test_the_bc7_copy_covers_whole_blocks(exe: Path, region: tuple[int, ...], says: str) -> None:
    r = srccut.run(exe, "e", *(str(v) for v in region))
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr


@pytest.mark.parametrize(
    ("w", "h", "levels", "says"),
    [
        (1024, 512, 11, "1" * 11),
        (3072, 1024, 12, "111111111011"),  # 768 blocks: level 9 is 6 texels, 2 blocks, and its view would have 1
        (614, 614, 10, "1101000111"),  # 154 blocks: levels 2, 4, 5 and 6 end in a block the halving loses
        (118, 70, 7, "1100011"),
    ],
)
def test_only_levels_the_view_cannot_cover_are_copied(exe: Path, w: int, h: int, levels: int, says: str) -> None:
    def blocks(v: int, level: int) -> tuple[int, int]:
        return (max(v >> level, 1) + 3) // 4, max((v + 3) // 4 >> level, 1)

    want = "".join(str(int(all(a == b for a, b in (blocks(w, x), blocks(h, x))))) for x in range(levels))
    r = srccut.run(exe, "f", str(w), str(h), str(levels))
    assert r.returncode == 0 and r.stdout.strip() == want == says, r.stderr


def test_a_second_device_gets_its_own_scratch_allocator(exe: Path) -> None:
    r = srccut.run(exe, "s")
    assert r.returncode == 0 and r.stdout.strip() == "1 2", r.stderr  # 6801eb1b
