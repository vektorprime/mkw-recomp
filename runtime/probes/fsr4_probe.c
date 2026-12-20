// --probe-fsr4: AMD FSR 4 upscaling (MKW_TEMPORAL=fsr4) on synthetic frames, without the game. The device is made as
// the game makes it (run it with MKW_TEMPORAL=fsr4: on Linux the start rule then enables what FSR 4's library needs),
// FSR 4 is asked for through vk_tmp_fsr4_load, which logs the library's version list and the pick, and 12 frames go
// through vk_tmp_fsr4_upscale, the code the game runs: 1280x720 to 2560x1440, a textured pattern moving by a known
// vector with its motion vectors (render pixels, from this frame to the last), a depth ramp (0 near, 1 far) and the
// runtime's jitter (Halton 2, 3; the picture moved by it, as vk_tmp_viewport moves the viewport). The last output is
// read back. It fails, exit 1 with one line naming the check, on: FSR 4 not available here (the reason), a context or
// dispatch error, a NaN, an output of one single value, an output whose mean is far from the input's. It prints the
// mean error against the pattern as it should be, a measure, not a check. MKW_FSR4_PROBE_OUT=<file.ppm> writes the
// picture. Explicit CPU waits: this checks the library's contract, not frame pacing.
// With MKW_TEMPORAL=fsr3 the same frames go through vk_tmp_ffx_upscale instead, FSR 3.1 as fsr3 runs it (on Windows
// pinned to the library's newest 3.x), so the pin is checked where no Radeon driver offers a 4.x (Wine, another GPU).
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_rec.h"
#include "vk_temporal.h"

#define RW 1280
#define RH 720
#define OW 2560
#define OH 1440
#define FRAMES 12
#define FAIL(...) do { printf("probe-fsr4: FAILED: " __VA_ARGS__); printf("\n"); return 1; } while (0)
#define CHECK(x) do { if (!(x)) FAIL("line %d: %s", __LINE__, #x); } while (0)

static const float VX = 3.25f, VY = -1.5f;   // the pattern's motion, render pixels per frame

static uint16_t half(float value) {   // round to nearest, no NaN or denormal needed here
    uint32_t bits;
    memcpy(&bits, &value, sizeof bits);
    uint32_t sign = bits >> 16 & 0x8000;
    int exp = (int)(bits >> 23 & 255) - 112;
    uint32_t man = bits & 0x7fffff;
    if (exp <= 0) return (uint16_t)sign;
    if (exp >= 31) return (uint16_t)(sign | 0x7c00);
    man = (man + 0xfff + (man >> 13 & 1)) >> 13;
    if (man >= 1024) man = 0, exp++;
    return exp >= 31 ? (uint16_t)(sign | 0x7c00) : (uint16_t)(sign | (uint32_t)exp << 10 | man);
}

static float unhalf(uint16_t h) {
    uint32_t sign = (uint32_t)(h & 0x8000) << 16, exp = h >> 10 & 31, man = h & 1023, bits;
    if (exp == 31) bits = sign | 0x7f800000 | man << 13;   // Inf, NaN
    else if (exp) bits = sign | (exp + 112) << 23 | man << 13;
    else if (!man) bits = sign;
    else {   // denormal
        exp = 113;
        while (!(man & 1024)) man <<= 1, exp--;
        bits = sign | exp << 23 | (man & 1023) << 13;
    }
    float f;
    memcpy(&f, &bits, sizeof f);
    return f;
}

static float halton(uint32_t i, uint32_t b) {   // vk_temporal.c's
    float f = 1, r = 0;
    for (uint32_t k = i; k > 0; k /= b) f /= (float)b, r += f * (float)(k % b);
    return r;
}

// The pattern at scene position (x, y) in render pixels, channel k, 0..1 (perceptual, as the game's tonemapped scene)
static float pattern(double x, double y, int k) {
    double p = .5 + .18 * sin(x * .21 + y * .047 + k) + .14 * cos(y * .17 - x * .031 + k * .7) +
               .1 * sin((x + y) * .067 + k * 1.3);
    return (float)p;
}

static void barrier(VkCommandBuffer cb) {
    VkMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2,
                          .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                          .srcAccessMask = VK_ACCESS_2_MEMORY_WRITE_BIT,
                          .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                          .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &b};
    vkCmdPipelineBarrier2(cb, &d);
}

static int submit_wait(VkCtx *c, VkCommandBuffer cb, VkFence fence) {
    if (vkEndCommandBuffer(cb) != VK_SUCCESS) return 0;
    VkCommandBufferSubmitInfo ci = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, .commandBuffer = cb};
    VkSubmitInfo2 si = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO_2, .commandBufferInfoCount = 1,
                        .pCommandBufferInfos = &ci};
    vk_queue_lock();
    VkResult r = vkQueueSubmit2(c->gfx_queue, 1, &si, fence);
    vk_queue_unlock();
    return r == VK_SUCCESS && vkWaitForFences(c->device, 1, &fence, VK_TRUE, 10000000000ull) == VK_SUCCESS;
}

int probe_fsr4(void) {
    printf("probe-fsr4: MKW_TEMPORAL=%s at the device's creation\n", cfg_value("MKW_TEMPORAL"));
    CHECK(vk_init());
    VkCtx *c = vk_ctx();
    printf("probe-fsr4: %s, Vulkan validation %d\n", c->props.deviceName, c->validation);
    const char *why = NULL;
    const int fsr3 = vk_tmp_engine() == VK_TMP_FSR3;   // the fsr3 path instead, on the same frames
    if (fsr3) {
        if (!vk_tmp_ffx_load()) FAIL("FSR 3.1 is not available here (the ffx lines above say why)");
    } else if (!vk_tmp_fsr4_load(&why))
        FAIL("FSR 4 is not available here: %s (the ffx[fsr4] lines above say why)", why);
    int recording = rec_suspend();

    // one host buffer: the inputs (colour RGBA16F, depth R32F, vectors RG16F), then the output (RGBA16F)
    const size_t color_b = (size_t)RW * RH * 8, depth_b = (size_t)RW * RH * 4, mv_b = (size_t)RW * RH * 4;
    const size_t in_b = color_b + depth_b + mv_b, out_b = (size_t)OW * OH * 8;
    VkBuffer staging;
    VmaAllocation memory;
    VmaAllocationInfo map;
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = in_b + out_b,
                             .usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    VmaAllocationCreateInfo host = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST,
                                    .flags = VMA_ALLOCATION_CREATE_MAPPED_BIT |
                                             VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT};
    CHECK(vmaCreateBuffer(c->vma, &bi, &host, &staging, &memory, &map) == VK_SUCCESS);
    uint8_t *bytes = map.pMappedData;
    uint16_t *color = (uint16_t *)bytes, *mv = (uint16_t *)(bytes + color_b + depth_b);
    float *depth = (float *)(bytes + color_b);
    const uint16_t *out = (const uint16_t *)(bytes + in_b);

    const VkFormat formats[4] = {VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R32_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
                                 VK_FORMAT_R16G16B16A16_SFLOAT};
    const uint32_t ws[4] = {RW, RW, RW, OW}, hs[4] = {RH, RH, RH, OH};
    VkImage images[4];
    VmaAllocation allocations[4];
    for (int i = 0; i < 4; i++) {
        VkImageCreateInfo im = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                                .format = formats[i], .extent = {ws[i], hs[i], 1}, .mipLevels = 1, .arrayLayers = 1,
                                .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                                .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                                         VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_STORAGE_BIT};
        VmaAllocationCreateInfo device = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
        CHECK(vmaCreateImage(c->vma, &im, &device, &images[i], &allocations[i], NULL) == VK_SUCCESS);
    }
    VkCommandPool pool;
    VkCommandPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                  .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
                                  .queueFamilyIndex = c->gfx_family};
    CHECK(vkCreateCommandPool(c->device, &pi, NULL, &pool) == VK_SUCCESS);
    VkCommandBuffer cb;
    VkCommandBufferAllocateInfo ca = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = pool,
                                      .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
    CHECK(vkAllocateCommandBuffers(c->device, &ca, &cb) == VK_SUCCESS);
    VkFence fence;
    VkFenceCreateInfo fi = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    CHECK(vkCreateFence(c->device, &fi, NULL, &fence) == VK_SUCCESS);

    double in_mean = 0;
    float jx = 0, jy = 0;
    for (int f = 0; f < FRAMES; f++) {
        // the runtime's jitter (vk_temporal.c next_jitter: 8 phases at least, 32 for a 2x upscale)
        uint32_t phases = (uint32_t)ceilf(8.f * 4.f), idx = (uint32_t)f % phases + 1;
        jx = halton(idx, 2) - .5f, jy = halton(idx, 3) - .5f;
        in_mean = 0;
        for (int y = 0; y < RH; y++)
            for (int x = 0; x < RW; x++) {
                size_t p = (size_t)y * RW + x;
                // the scene point this pixel's centre shows: the viewport moved by the jitter, the pattern by the motion
                double sx = x + .5 - jx - VX * f, sy = y + .5 - jy - VY * f;
                for (int k = 0; k < 3; k++) {
                    float v = pattern(sx, sy, k);
                    color[p * 4 + k] = half(v);
                    in_mean += v;
                }
                color[p * 4 + 3] = half(1.f);
                depth[p] = .2f + .6f * (float)y / RH;
                mv[p * 2] = half(-VX), mv[p * 2 + 1] = half(-VY);   // to where it was in the last frame
            }
        in_mean /= 3.0 * RW * RH;
        CHECK(vmaFlushAllocation(c->vma, memory, 0, in_b) == VK_SUCCESS);
        if (f) CHECK(vkResetFences(c->device, 1, &fence) == VK_SUCCESS);
        CHECK(vkResetCommandBuffer(cb, 0) == VK_SUCCESS);
        VkCommandBufferBeginInfo begin = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                                          .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
        CHECK(vkBeginCommandBuffer(cb, &begin) == VK_SUCCESS);
        if (!f)
            for (int i = 0; i < 4; i++) {   // every image of the replay stays in GENERAL (vk_tmp_ffx.cpp)
                VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                                           .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                                           .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT,
                                           .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED,
                                           .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                                           .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                           .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                           .image = images[i],
                                           .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
                VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                                      .pImageMemoryBarriers = &b};
                vkCmdPipelineBarrier2(cb, &d);
            }
        barrier(cb);
        const VkDeviceSize offs[3] = {0, color_b, color_b + depth_b};
        for (int i = 0; i < 3; i++) {
            VkBufferImageCopy cp = {.bufferOffset = offs[i], .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
                                    .imageExtent = {RW, RH, 1}};
            vkCmdCopyBufferToImage(cb, staging, images[i], VK_IMAGE_LAYOUT_GENERAL, 1, &cp);
        }
        barrier(cb);
        VkTmpRes rc = {images[0], formats[0], RW, RH}, rz = {images[1], formats[1], RW, RH},
                 rm = {images[2], formats[2], RW, RH}, ro = {images[3], formats[3], OW, OH};
        if (!(fsr3 ? vk_tmp_ffx_upscale : vk_tmp_fsr4_upscale)(cb, &rc, &rz, &rm, &ro, jx, jy, !f, 1000.f / 60, .1f,
                                                               1000.f, 1.0472f, 0, 0.f))
            FAIL("frame %d: the upscale did not run (a context or dispatch error: the ffx lines above)", f);
        barrier(cb);
        if (f == FRAMES - 1) {
            VkBufferImageCopy cp = {.bufferOffset = in_b, .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
                                    .imageExtent = {OW, OH, 1}};
            vkCmdCopyImageToBuffer(cb, images[3], VK_IMAGE_LAYOUT_GENERAL, staging, 1, &cp);
            VkMemoryBarrier2 read = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2,
                                     .srcStageMask = VK_PIPELINE_STAGE_2_COPY_BIT,
                                     .srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT,
                                     .dstStageMask = VK_PIPELINE_STAGE_2_HOST_BIT,
                                     .dstAccessMask = VK_ACCESS_2_HOST_READ_BIT};
            VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1,
                                   .pMemoryBarriers = &read};
            vkCmdPipelineBarrier2(cb, &di);
        }
        if (!submit_wait(c, cb, fence)) FAIL("frame %d: the submission failed or did not finish in 10 s", f);
    }
    CHECK(vmaInvalidateAllocation(c->vma, memory, in_b, out_b) == VK_SUCCESS);

    // the last output against the checks, and against the pattern as it should be there (output pixels, no jitter)
    long bad = 0;
    double mean = 0, err = 0;
    float lo = INFINITY, hi = -INFINITY;
    long n_err = 0;
    for (int y = 0; y < OH; y++)
        for (int x = 0; x < OW; x++)
            for (int k = 0; k < 3; k++) {
                float v = unhalf(out[((size_t)y * OW + x) * 4 + k]);
                if (!isfinite(v)) {
                    bad++;
                    continue;
                }
                mean += v, lo = v < lo ? v : lo, hi = v > hi ? v : hi;
                if (x >= 64 && x < OW - 64 && y >= 64 && y < OH - 64) {   // the edges see the pattern come in
                    double sx = (x + .5) * RW / OW - VX * (FRAMES - 1), sy = (y + .5) * RH / OH - VY * (FRAMES - 1);
                    err += fabs(v - pattern(sx, sy, k)), n_err++;
                }
            }
    mean /= 3.0 * OW * OH - (double)bad;
    err /= n_err ? (double)n_err : 1;
    printf("probe-fsr4: %dx%d -> %dx%d, %d frames: output mean %.4f (input %.4f), range %.4f..%.4f, "
           "mean error against the pattern %.4f, non-finite values %ld, validation errors %ld\n",
           RW, RH, OW, OH, FRAMES, mean, in_mean, lo, hi, err, bad, vk_validation_errors_total());
    // MKW_FSR4_PROBE_OUT=<file.ppm>: --probe-fsr4 writes its last output there, to look at
    const char *path = cfg_get("MKW_FSR4_PROBE_OUT");
    if (path && *path) {
        FILE *f = fopen(path, "wb");
        if (!f) FAIL("MKW_FSR4_PROBE_OUT=%s cannot be written", path);
        fprintf(f, "P6\n%d %d\n255\n", OW, OH);
        for (size_t p = 0; p < (size_t)OW * OH; p++)
            for (int k = 0; k < 3; k++) {
                float v = unhalf(out[p * 4 + k]);
                fputc(isfinite(v) ? (int)lrintf(fminf(fmaxf(v, 0.f), 1.f) * 255.f) : 255, f);
            }
        if (fclose(f)) FAIL("MKW_FSR4_PROBE_OUT=%s: the write failed", path);
        printf("probe-fsr4: the output is in %s\n", path);
    }
    vk_tmp_ffx_shutdown();
    vkDestroyFence(c->device, fence, NULL);
    vkDestroyCommandPool(c->device, pool, NULL);
    for (int i = 0; i < 4; i++) vmaDestroyImage(c->vma, images[i], allocations[i]);
    vmaDestroyBuffer(c->vma, staging, memory);
    rec_resume(recording);
    if (bad) FAIL("%ld non-finite values in the output", bad);
    if (!(hi > lo)) FAIL("the output is one single value (%.4f)", lo);
    if (fabs(mean - in_mean) > .1) FAIL("the output's mean %.4f is far from the input's %.4f", mean, in_mean);
    if (vk_validation_errors_total()) FAIL("%ld Vulkan validation errors", vk_validation_errors_total());
    printf("probe-fsr4: passed%s\n", fsr3 ? " (FSR 3.1, MKW_TEMPORAL=fsr3)" : "");
    return 0;
}
