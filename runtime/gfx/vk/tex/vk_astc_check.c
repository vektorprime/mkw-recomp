// The ASTC direct store checked on the player's own driver (vk_astc.c, MKW_ASTC_STORE, #1128).
//
// The direct store writes the decoder's or the BC encoder's output straight into the image, through an uncompressed view
// of each level over all its layers (maintenance6's blockTexelViewCompatibleMultipleLayers), instead of a copy from a
// buffer. A driver can say it supports that view and still place it wrong: NVIDIA's steps from layer to layer by the
// level's size, not the whole chain's, and the race's ground drew as strips and garbage (#1188, fixed in 0.1.25 with a
// rule for that driver alone). AMD's Windows driver (#1217) and Intel's (#925, #1190) report the same view, and nobody
// knew whether they place it right. So each start writes a few small textures both ways on a thread of its own and
// compares them block for block; a shape that differs keeps the copy, and the log says which. Until the answer, every
// image is made for the copy: the path is fixed when an image is made (vk_tex_image.c), never mixed in one image.
//
// The comparison is also --probe-astc's (runtime/probes/astc_probe.c), which prints every shape.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "host.h"
#include "platform/platform.h"
#include "vk.h"

// ---------------------------------------------------------------- the decision, free of Vulkan

enum { CAT_BC_ARRAY_MIPS, CAT_BC, CAT_RGBA8, NCAT };
static const char *const cat_name[NCAT] = {"BC arrays with mipmaps", "other BC images", "RGBA8 images"};

// The shape an image's store falls in: NVIDIA got the BC arrays with more than one level wrong and the rest right.
static int store_cat(uint32_t levels, uint32_t layers, int bc) {
    if (!bc) return CAT_RGBA8;
    return levels > 1 && layers > 1 ? CAT_BC_ARRAY_MIPS : CAT_BC;
}

// -1 not checked yet (or the check is still running): the copy; 0 differs or could not be checked: the copy; 1 as the copy
static int verdict[NCAT] = {-1, -1, -1};
static PlatMutex vlock = PLAT_MUTEX_INIT;
static PlatCond vdone = PLAT_COND_INIT;
static int vstarted, vfinished;

static int store_allowed(int cat) {
    plat_mutex_lock(&vlock);
    int v = verdict[cat];
    plat_mutex_unlock(&vlock);
    return v == 1;
}

// ---------------------------------------------------------------- one shape, both ways

static void barrier(VkCommandBuffer cb, VkPipelineStageFlags2 src, VkAccessFlags2 sa, VkPipelineStageFlags2 dst,
                    VkAccessFlags2 da) {
    VkMemoryBarrier2 mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2, .srcStageMask = src, .srcAccessMask = sa,
                           .dstStageMask = dst, .dstAccessMask = da};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &mb};
    vkCmdPipelineBarrier2(cb, &di);
}
#define ALL_RW VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT

// An ASTC void-extent block of one colour (RGBA16), its extent all ones: every texel that colour.
static void void_block(uint8_t b[16], const uint16_t rgba[4]) {
    uint64_t lo = 0x1FC | 3ull << 10 | 0x1FFFull << 12 | 0x1FFFull << 25 | 0x1FFFull << 38 | 0x1FFFull << 51;
    memcpy(b, &lo, 8), memcpy(b + 8, rgba, 8);
}

// The shape (kind 0: RGBA8 sRGB, 1: BC7 sRGB as the terrain's arrays, 2: BC1; footprint bw x bw; levels 0: the whole
// chain) stored both ways into images made as vk_tex_image.c makes them, every layer and level one colour of its own
// so a block out of place names where it belongs. 1 when it ran; r gets the count of layers and levels that differ
// from the copy, and say (optional) a line for each of the first that do.
int vk_astc_store_compare(uint32_t bw, uint32_t w0, uint32_t h0, uint32_t layers, uint32_t levels, int kind,
                          VkAstcStoreResult *r, void (*say)(void *ctx, const char *line), void *ctx) {
    VkCtx *c = vk_ctx();
    const char *name = kind == 2 ? "BC1" : kind ? "BC7" : "RGBA8";
    memset(r, 0, sizeof *r);
    if (!levels)
        for (uint32_t m = w0 > h0 ? w0 : h0; m; m >>= 1) levels++;
    if (!c || levels > 16 || layers > 16) return snprintf(r->why, sizeof r->why, "too many levels or layers"), 0;
    VkDeviceSize blk = kind == 2 ? 8 : kind ? 16 : 4, in = 0, out = 0, bout[16], lsz[16];
    VkAstcRegion ar[16];
    uint32_t lw[16], lh[16], ux[16];   // ux: blocks or texels a row
    for (uint32_t l = 0; l < levels; l++) {
        lw[l] = w0 >> l ? w0 >> l : 1, lh[l] = h0 >> l ? h0 >> l : 1, ux[l] = kind ? (lw[l] + 3) / 4 : lw[l];
        ar[l] = (VkAstcRegion){.src = in, .w = lw[l], .h = lh[l], .slices = layers, .level = l, .layers = layers};
        in += (VkDeviceSize)((lw[l] + bw - 1) / bw) * ((lh[l] + bw - 1) / bw) * 16 * layers;
        lsz[l] = (VkDeviceSize)ux[l] * (kind ? (lh[l] + 3) / 4 : lh[l]) * blk, bout[l] = out, out += lsz[l] * layers;
    }
    uint8_t *astc = malloc(in);
    if (!astc) return snprintf(r->why, sizeof r->why, "no memory"), 0;
    for (uint32_t l = 0; l < levels; l++)
        for (uint32_t y = 0; y < layers; y++) {
            VkDeviceSize nb = (VkDeviceSize)((lw[l] + bw - 1) / bw) * ((lh[l] + bw - 1) / bw);
            uint16_t rgba[4] = {(uint16_t)((16 * y + 8) * 257), (uint16_t)((16 * l + 8) * 257), 0x4040, 0xFFFF};
            for (VkDeviceSize k = 0; k < nb; k++) void_block(astc + ar[l].src + (y * nb + k) * 16, rgba);
        }
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                            .format = kind == 2 ? VK_FORMAT_BC1_RGB_UNORM_BLOCK
                                      : kind    ? VK_FORMAT_BC7_SRGB_BLOCK
                                                : VK_FORMAT_R8G8B8A8_SRGB,
                            .extent = {w0, h0, 1}, .mipLevels = levels, .arrayLayers = layers,
                            .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                                     VK_IMAGE_USAGE_SAMPLED_BIT};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    VkImage im[2] = {VK_NULL_HANDLE, VK_NULL_HANDLE};   // 0 the copy, 1 the direct store
    VmaAllocation ia[2] = {NULL, NULL};
    int ok = 1;
    for (int s = 0; s < 2 && ok; s++) {
        VkImageCreateInfo x = ci;
        if (s) {   // as vk_tex_image.c create_tex_ makes them
            x.usage |= VK_IMAGE_USAGE_STORAGE_BIT;
            x.flags |= VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT | VK_IMAGE_CREATE_EXTENDED_USAGE_BIT |
                       (kind ? VK_IMAGE_CREATE_BLOCK_TEXEL_VIEW_COMPATIBLE_BIT : 0);
        }
        if (vmaCreateImage(c->vma, &x, &ai, &im[s], &ia[s], NULL) != VK_SUCCESS)
            snprintf(r->why, sizeof r->why, "%s %ux%ux%u: image %d not made", name, w0, h0, layers, s), ok = 0;
    }
    VkBuffer sb, fb, rb[2] = {VK_NULL_HANDLE, VK_NULL_HANDLE};
    VmaAllocation ra[2] = {NULL, NULL};
    uint8_t *map[2] = {NULL, NULL};
    VkBufferImageCopy cp[16];   // every layer of each level, the levels one after the other (bout)
    for (uint32_t l = 0; l < levels; l++)
        cp[l] = (VkBufferImageCopy){.bufferOffset = bout[l], .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, l, 0, layers},
                                    .imageExtent = {lw[l], lh[l], 1}};
    if (ok) {
        VkCommandBuffer cb = vk_upload_begin();
        memcpy(vk_staging(in, &sb, NULL), astc, in);
        memset(vk_staging(out, &fb, NULL), 0xEE, out);   // both images start as 0xEE blocks: what the store skips shows
        for (int s = 0; s < 2; s++) {
            map[s] = vk_staging(out, &rb[s], &ra[s]);
            VkImageMemoryBarrier2 ib = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                                        .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                                        .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT,
                                        .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                                        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                        .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .image = im[s],
                                        .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, VK_REMAINING_MIP_LEVELS, 0,
                                                             VK_REMAINING_ARRAY_LAYERS}};
            VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                                   .pImageMemoryBarriers = &ib};
            vkCmdPipelineBarrier2(cb, &di);
            vkCmdCopyBufferToImage(cb, fb, im[s], VK_IMAGE_LAYOUT_GENERAL, levels, cp);
        }
        for (int s = 0; s < 2 && ok; s++) {
            barrier(cb, ALL_RW, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT);   // as upload_
            if (s) vk_astc_store_next(w0, h0);
            if (!vk_astc_record(cb, sb, in, ar, (int)levels, bw, bw, kind != 2, im[s], VK_IMAGE_ASPECT_COLOR_BIT, kind,
                                VK_NULL_HANDLE))
                snprintf(r->why, sizeof r->why, "%s %ux%ux%u: not recorded (%d)", name, w0, h0, layers, s), ok = 0;
            barrier(cb, ALL_RW, ALL_RW);
        }
        for (int s = 0; s < 2; s++) vkCmdCopyImageToBuffer(cb, im[s], VK_IMAGE_LAYOUT_GENERAL, rb[s], levels, cp);
        barrier(cb, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT,
                VK_ACCESS_2_HOST_READ_BIT);
        vk_upload_end();
        vk_upload_flush(1);
        for (int s = 0; s < 2; s++) vmaInvalidateAllocation(c->vma, ra[s], 0, VK_WHOLE_SIZE);
    }
    // Every layer and level against the copy's; a differing block is looked up among the copy's (one colour each)
    for (uint32_t l = 0; l < levels && ok; l++)
        for (uint32_t y = 0; y < layers; y++) {
            const uint8_t *want = map[0] + bout[l] + y * lsz[l], *got = map[1] + bout[l] + y * lsz[l];
            uint32_t nb = (uint32_t)(lsz[l] / blk), diff = 0, first = 0;
            for (uint32_t k = 0; k < nb; k++)
                if (memcmp(want + k * blk, got + k * blk, blk) && !diff++) first = k;
            r->subs++;
            if (!diff) continue;
            r->bad++;
            if (!say) continue;
            const uint8_t *g = got + first * blk;
            char whose[64] = "no block of the copy's", line[256];
            for (uint32_t l2 = 0; l2 < levels && whose[0] == 'n'; l2++)
                for (uint32_t y2 = 0; y2 < layers; y2++)
                    if (!memcmp(map[0] + bout[l2] + y2 * lsz[l2], g, blk)) {
                        snprintf(whose, sizeof whose, "the copy's level %u layer %u", l2, y2);
                        break;
                    }
            uint32_t fill = 0;
            while (fill < blk && g[fill] == 0xEE) fill++;
            if (fill == blk) snprintf(whose, sizeof whose, "the 0xEE fill: not written");
            snprintf(line, sizeof line, "store %s %ux%ux%u level %u (%ux%u) layer %u: %u of %u %s differ, the first "
                     "(%u,%u) holds %s", name, w0, h0, layers, l, lw[l], lh[l], y, diff, nb, kind ? "blocks" : "texels",
                     first % ux[l], first / ux[l], whose);
            say(ctx, line);
        }
    r->levels = levels;
    for (int s = 0; s < 2; s++) {
        if (rb[s]) vmaDestroyBuffer(c->vma, rb[s], ra[s]);
        if (im[s]) vk_defer_image(im[s], ia[s]);
    }
    vk_upload_flush(0);
    free(astc);
    return ok;
}

// ---------------------------------------------------------------- the check at start

static const struct { uint32_t bw, w, h, layers, levels; int kind, cat; } checks[] = {
    {8, 64, 64, 3, 0, 1, CAT_BC_ARRAY_MIPS},   // NVIDIA 616.56: 18 of 21 layers and levels wrong (#1188)
    {8, 64, 64, 3, 0, 2, CAT_BC_ARRAY_MIPS},   // BC1 through its own 8-byte view
    {8, 64, 64, 1, 0, 1, CAT_BC},
    {8, 118, 70, 1, 0, 1, CAT_BC},             // stored and copied by level (vk_astc.c store_fits)
    {8, 64, 64, 3, 1, 1, CAT_BC},
    {8, 64, 64, 3, 0, 0, CAT_RGBA8},
};

static void check_thread(void *arg) {
    (void)arg;
    uint64_t t0 = plat_now_ns();
    int v[NCAT] = {1, 1, 1};
    uint32_t bad[NCAT] = {0}, subs[NCAT] = {0};
    char why[NCAT][96] = {{0}};
    int bc = vk_astc_bc7();
    for (size_t i = 0; i < sizeof checks / sizeof *checks; i++) {
        int k = checks[i].cat;
        if (!v[k]) continue;
        if (checks[i].kind && !bc) {   // no BC re-encoding: no BC image takes the store either
            v[k] = 0, snprintf(why[k], sizeof why[k], "no BC re-encoding");
            continue;
        }
        VkAstcStoreResult r;
        if (!vk_astc_store_compare(checks[i].bw, checks[i].w, checks[i].h, checks[i].layers, checks[i].levels,
                                   checks[i].kind, &r, NULL, NULL)) {
            v[k] = 0, snprintf(why[k], sizeof why[k], "not checked: %s", r.why);
            continue;
        }
        bad[k] += r.bad, subs[k] += r.subs;
        if (r.bad) v[k] = 0;
    }
    char msg[512];
    int n = 0;
    for (int k = 0; k < NCAT; k++)
        n += snprintf(msg + n, sizeof msg - (size_t)n, "%s%s %s", k ? "; " : "", cat_name[k],
                      v[k] ? "as the copy: stored"
                      : why[k][0] ? why[k]
                                  : "differ from the copy: copied");
    rt_log("vk: ASTC direct store checked on this driver in %.1f ms: %s", (double)(plat_now_ns() - t0) / 1e6, msg);
    for (int k = 0; k < NCAT; k++)
        if (!v[k] && bad[k])
            rt_log("vk: ASTC direct store: %s, %u of %u layers and levels differ from the copy", cat_name[k], bad[k],
                   subs[k]);
    plat_mutex_lock(&vlock);
    memcpy(verdict, v, sizeof v);
    vfinished = 1;
    plat_cond_broadcast(&vdone);
    plat_mutex_unlock(&vlock);
}

void vk_astc_store_check_start(void) {
    if (__atomic_exchange_n(&vstarted, 1, __ATOMIC_ACQ_REL)) return;
    if (!plat_thread_spawn(check_thread, NULL, "astc store check", 0)) {
        rt_log("vk: ASTC direct store: the check could not start: copied");
        plat_mutex_lock(&vlock);
        vfinished = 1;
        plat_cond_broadcast(&vdone);
        plat_mutex_unlock(&vlock);
    }
}

void vk_astc_store_check_wait(void) {
    if (!__atomic_load_n(&vstarted, __ATOMIC_ACQUIRE)) return;   // never started: nothing to wait for, all copied
    plat_mutex_lock(&vlock);
    while (!vfinished) plat_cond_wait(&vdone, &vlock);
    plat_mutex_unlock(&vlock);
}

int vk_astc_store_shape_ok(uint32_t levels, uint32_t layers, int bc) { return store_allowed(store_cat(levels, layers, bc)); }
