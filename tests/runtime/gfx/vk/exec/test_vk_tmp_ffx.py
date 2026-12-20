"""The FSR glue of runtime/gfx/vk/exec/vk_tmp_ffx.cpp (context_for, versions_of, ffx_pick_version, upscale_pinned, the
fsr3 and fsr4 entry points, vram_of, message, surface), cut from the real source and built as C++ over stand-ins for
the FidelityFX API and Vulkan types, with a fake provider that counts the contexts it makes and lists the versions it
is given:

- up to three upscaling contexts are kept, one per output size, HDR state and provider version: a frame reuses one
  whose output matches and whose maximum render size holds its own (the game's dynamic resolution renders smaller), says
  when the context changed (the dispatch then resets the history), and a fourth size sends the least recently used one
  to the completion thread (vk_tmp_defer) instead of destroying it under a submission still recording. A version is
  pinned with ffxOverrideVersion after the backend description, and the log names the provider each context got.
- the version pick, one test per row of the spec's table: the greatest (minor, patch) of the wanted major, as numbers,
  the first of equals; a name without N.N.N at its start is never picked. The library is asked for its list once per
  major (count, then ids and names); a refused or empty list, or the older single library, pins nothing.
- the entry points on the API path (vk_tmp_fsr4_upscale, vk_tmp_ffx_upscale): with a library listing 4.x and 3.x,
  fsr4 and fsr3 each make their own context pinned to their own version; with no 4.x, fsr4 makes none and says why
  once.
- Linux's FSR 4 library (amd_fidelityfx_upscaler_vk.so), on real temporary folders and fake libraries the test builds:
  the lookup order (MKW_FSR4_LIBRARY, the game folder, mkw's; a relative or missing override and a path longer than
  the buffer are said and skipped, nothing written past it), the derivatives rule (one test per row of the spec's
  table), what a library offers (loaded, an entry point missing, nothing or no 4.x listed, not a library, a device
  made without FSR 4 asked for at the start), the start rule of the device's two extensions, and its context: pinned to
  the 4.x, both backend descriptions chained, a refused one saying whether descriptor buffers are missing.
- a context the provider refuses is no context (no dispatch on it), logged 4 times at most; the older single library
  (amd_fidelityfx_vk.dll) gets the deprecated backend descriptor, the loader the current one, a Linux FSR 4 library
  both.
- the VRAM a context takes is logged in MiB, rounded (#880); the provider's messages become ASCII, 40 at most.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_tmp_ffx.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_tmp_ffx.cpp"
LINUX = sys.platform.startswith("linux")
LIB = "amd_fidelityfx_upscaler_vk.so"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <atomic>
#include <chrono>
#include <mutex>
#include <thread>
#ifdef __linux__
#include <dlfcn.h>
#include <limits.h>
#include <unistd.h>
#endif

// ---- stand-ins: Vulkan
typedef void *VkDevice, *VkPhysicalDevice, *VkImage, *VkCommandBuffer;
typedef void (*PFN_vkVoidFunction)(void);
enum VkFormat {
    VK_FORMAT_UNDEFINED, VK_FORMAT_B10G11R11_UFLOAT_PACK32, VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
    VK_FORMAT_R32_SFLOAT, VK_FORMAT_D32_SFLOAT, VK_FORMAT_D32_SFLOAT_S8_UINT, VK_FORMAT_R8G8B8A8_UNORM,
    VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_A2B10G10R10_UNORM_PACK32, VK_FORMAT_R8_UNORM
};
static PFN_vkVoidFunction vkGetDeviceProcAddr(VkDevice d, const char *n) { (void)d, (void)n; return nullptr; }
static void vkDeviceWaitIdle(VkDevice d) { (void)d; }
struct VkCtx { VkDevice device; VkPhysicalDevice phys; };
static VkCtx the_ctx = {(VkDevice)1, (VkPhysicalDevice)2};
static const VkCtx *vk_ctx() { return &the_ctx; }
struct VkTmpRes { VkImage image; VkFormat format; uint32_t w, h; };

// ---- stand-ins: the FidelityFX API
typedef void *ffxContext;
typedef uint32_t ffxReturnCode_t;
enum { FFX_API_RETURN_OK, FFX_API_RETURN_ERROR };
struct ffxApiHeader { uint64_t type; ffxApiHeader *pNext; };
typedef ffxApiHeader ffxQueryDescHeader;
typedef ffxReturnCode_t (*PfnFfxCreateContext)(ffxContext *, ffxApiHeader *, const void *);
typedef ffxReturnCode_t (*PfnFfxDestroyContext)(ffxContext *, const void *);
typedef ffxReturnCode_t (*PfnFfxConfigure)(ffxContext *, const ffxApiHeader *);
typedef ffxReturnCode_t (*PfnFfxQuery)(ffxContext *, ffxApiHeader *);
typedef ffxReturnCode_t (*PfnFfxDispatch)(ffxContext *, const ffxApiHeader *);
struct FfxApiEffectMemoryUsage { uint64_t totalUsageInBytes, aliasableUsageInBytes; };
struct FfxApiDimensions2D { uint32_t width, height; };
enum {
    FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE = 1, FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK,
    FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK_DEPRECATED, FFX_API_QUERY_DESC_TYPE_UPSCALE_GPU_MEMORY_USAGE,
    FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION = 1 << 4, FFX_UPSCALE_ENABLE_HIGH_DYNAMIC_RANGE = 1 << 5,
    FFX_API_MESSAGE_TYPE_ERROR = 0, FFX_API_MESSAGE_TYPE_WARNING = 1,
};
enum {
    FFX_API_SURFACE_FORMAT_UNKNOWN, FFX_API_SURFACE_FORMAT_R11G11B10_FLOAT, FFX_API_SURFACE_FORMAT_R16G16B16A16_FLOAT,
    FFX_API_SURFACE_FORMAT_R16G16_FLOAT, FFX_API_SURFACE_FORMAT_R32_FLOAT, FFX_API_SURFACE_FORMAT_R8G8B8A8_UNORM,
    FFX_API_SURFACE_FORMAT_R8G8B8A8_SRGB, FFX_API_SURFACE_FORMAT_R10G10B10A2_UNORM
};
struct ffxCreateContextDescUpscale {
    ffxApiHeader header;
    uint32_t flags;
    FfxApiDimensions2D maxRenderSize, maxUpscaleSize;
    void (*fpMessage)(uint32_t, const wchar_t *);
};
struct ffxCreateBackendVKDesc {
    ffxApiHeader header;
    struct { VkDevice vkDevice; VkPhysicalDevice vkPhysicalDevice; PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *); } deviceContext;
};
struct ffxCreateBackendVKDesc_DEPRECATED {
    ffxApiHeader header;
    VkDevice vkDevice;
    VkPhysicalDevice vkPhysicalDevice;
    PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *);
};
struct ffxQueryDescUpscaleGetGPUMemoryUsage { ffxApiHeader header; FfxApiEffectMemoryUsage *gpuMemoryUsageUpscaler; };
// the version list, the pin and the provider's name (values of the harness's own, apart from the ones above)
enum { FFX_API_QUERY_DESC_TYPE_GET_VERSIONS = 10, FFX_API_DESC_TYPE_OVERRIDE_VERSION,
       FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION };
struct VkDeviceContext {
    VkDevice vkDevice;
    VkPhysicalDevice vkPhysicalDevice;
    PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *);
};
struct ffxQueryDescGetVersions {
    ffxApiHeader header;
    uint64_t createDescType;
    void *device;
    uint64_t *outputCount, *versionIds;
    const char **versionNames;
};
struct ffxOverrideVersion { ffxApiHeader header; uint64_t versionId; };
struct ffxQueryGetProviderVersion { ffxApiHeader header; uint64_t versionId; const char *versionName; };
struct FfxApiResourceDescription { uint32_t type, format, width, height, depth, mipCount, flags, usage; };
struct FfxApiResource { void *resource; FfxApiResourceDescription description; uint32_t state; };
enum { FFX_API_RESOURCE_TYPE_TEXTURE2D, FFX_API_RESOURCE_FLAGS_NONE, FFX_API_RESOURCE_USAGE_UAV,
       FFX_API_RESOURCE_USAGE_READ_ONLY };
enum { FFX_API_RESOURCE_STATE_COMMON = 1, FFX_API_RESOURCE_STATE_UNORDERED_ACCESS = 2,   // ffx_api_types.h's
       FFX_API_RESOURCE_STATE_COMPUTE_READ = 4 };
static FfxApiResource ffxApiGetResourceVK(void *image, FfxApiResourceDescription d, uint32_t state) {
    return {image, d, state};
}
struct FfxApiFloatCoords2D { float x, y; };
enum { FFX_API_DISPATCH_DESC_TYPE_UPSCALE = 20, FFX_UPSCALE_FLAG_NON_LINEAR_COLOR_SRGB = 1 << 1 };
struct ffxDispatchDescUpscale {
    ffxApiHeader header;
    void *commandList;
    FfxApiResource color, depth, motionVectors, exposure, output;
    FfxApiFloatCoords2D jitterOffset, motionVectorScale;
    FfxApiDimensions2D renderSize, upscaleSize;
    bool enableSharpening;
    float sharpness, frameTimeDelta, preExposure;
    bool reset;
    float cameraNear, cameraFar, cameraFovAngleVertical, viewSpaceToMetersFactor;
    uint32_t flags;
};

// ---- the runtime around it
static char logbuf[1024];   // the lookup's lines carry two temporary folders
static int nlogs;
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(logbuf, sizeof logbuf, fmt, ap);
    va_end(ap);
    nlogs++;
    printf("log %s\n", logbuf);
}
struct PlatMutex { std::mutex m; };   // platform.h's lock, zero-initialised there
#define PLAT_MUTEX_INIT {}
static void plat_mutex_lock(PlatMutex *m) { m->m.lock(); }
static void plat_mutex_unlock(PlatMutex *m) { m->m.unlock(); }
static void (*deferred_fn)(void *);
static void *deferred_arg;
static int ndeferred;
static void vk_tmp_defer(void (*fn)(void *), void *arg) { deferred_fn = fn, deferred_arg = arg, ndeferred++; }
// the settings, paths and engine the FSR 4 library's lookup reads (MKW_FSR4_LIBRARY, the game folder, mkw's folder)
static const char *fsr4_override, *game_dir = "";
static const char *cfg_get(const char *k) { return !strcmp(k, "MKW_FSR4_LIBRARY") ? fsr4_override : nullptr; }
static const char *cfg_game_dir() { return game_dir; }
static int plat_exe_path(char *out, size_t cap) { return snprintf(out, cap, "/nonexistent/mkw") < (int)cap; }
enum { VK_TMP_OFF, VK_TMP_DLSS, VK_TMP_FSR3, VK_TMP_FSR4 };
static int engine_asked;
static int vk_tmp_engine() { return engine_asked; }
extern "C" int vk_tmp_fsr4_library_path(char *out, size_t cap);
#ifndef WITH_API
extern "C" int vk_tmp_fsr4_library_path(char *out, size_t cap) { (void)out, (void)cap; return 0; }
#endif

namespace {
#include "ffx.inc"
}

// ---- a fake provider
static intptr_t next_ctx = 0x100;
static int refuse, created, destroyed;
static uint64_t last_backend, last_override, vram_bytes;
static char chain[64];   // the types of the descriptions chained to the last create
// the versions it lists (ids 1000, 1001...), whether that list fails, how often it was asked and with which device
static const char *listed[8];
static uint64_t nlisted;
static int list_fails, list_queries;
static VkDevice list_device;
// a list that takes its time ("race", "loadrace"): a second thread asks while the first is inside the library
static int list_slow_ms;
static std::atomic<int> list_entered;
static void wait_entered() {
    while (!list_entered.load()) std::this_thread::sleep_for(std::chrono::milliseconds(1));
}
static ffxReturnCode_t fake_create(ffxContext *c, ffxApiHeader *h, const void *a) {
    (void)a;
    last_backend = h->pNext ? h->pNext->type : 0;
    last_override = 0, chain[0] = 0;
    for (ffxApiHeader *p = h->pNext; p; p = p->pNext) {
        if (p->type == FFX_API_DESC_TYPE_OVERRIDE_VERSION) last_override = ((ffxOverrideVersion *)p)->versionId;
        size_t n = strlen(chain);
        snprintf(chain + n, sizeof chain - n, " %llu", (unsigned long long)p->type);
    }
    if (refuse) return FFX_API_RETURN_ERROR;
    *c = (ffxContext)next_ctx++;
    created++;
    return FFX_API_RETURN_OK;
}
static ffxReturnCode_t fake_destroy(ffxContext *c, const void *a) { (void)c, (void)a; destroyed++; return 0; }
static int destroyed_other;   // by a second library's own entry point ("library")
static ffxReturnCode_t other_destroy(ffxContext *c, const void *a) { (void)c, (void)a; destroyed_other++; return 0; }
static ffxReturnCode_t fake_query(ffxContext *c, ffxApiHeader *h) {
    if (h->type == FFX_API_QUERY_DESC_TYPE_GET_VERSIONS) {
        ffxQueryDescGetVersions *q = (ffxQueryDescGetVersions *)h;
        list_queries++;
        list_device = q->device ? ((VkDeviceContext *)q->device)->vkDevice : nullptr;
        if (c || list_fails) return FFX_API_RETURN_ERROR;   // a global query: no context
        if (list_slow_ms) {
            list_entered.store(1);
            std::this_thread::sleep_for(std::chrono::milliseconds(list_slow_ms));
        }
        uint64_t n = nlisted;
        if (q->versionIds || q->versionNames) {
            if (n > *q->outputCount) n = *q->outputCount;
            for (uint64_t i = 0; i < n; i++) {
                if (q->versionIds) q->versionIds[i] = 1000 + i;
                if (q->versionNames) q->versionNames[i] = listed[i];
            }
        }
        *q->outputCount = n;
        return FFX_API_RETURN_OK;
    }
    if (h->type == FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION) {
        ffxQueryGetProviderVersion *q = (ffxQueryGetProviderVersion *)h;
        q->versionId = 3010006, q->versionName = "fake 3.1.6";
        return FFX_API_RETURN_OK;
    }
    ((ffxQueryDescUpscaleGetGPUMemoryUsage *)h)->gpuMemoryUsageUpscaler->totalUsageInBytes = vram_bytes;
    return FFX_API_RETURN_OK;
}

static uint64_t want_version;   // the provider version the frame asks for (0: the library's choice)
static void frame(uint32_t mw, uint32_t mh, uint32_t ow, uint32_t oh, int hdr) {
    int changed = -1;
    int ok = context_for(A, mw, mh, ow, oh, hdr, want_version, &changed);
    printf("%ux%u->%ux%u%s: ok %d changed %d slot %d ctx %llx made %d\n", mw, mh, ow, oh, hdr ? " hdr" : "", ok,
           changed, U.cur, (unsigned long long)(intptr_t)U.ctx, created);
}

#ifdef WITH_API
// The entry points vk_temporal.c calls: on the API path Windows takes (Linux's fsr3 returns into the compiled-in SDK
// first), or with LINUX_API on Linux's, where fsr4 loads its own library (a fake built by the test).
extern "C" int vk_tmp_ffx_load(void) { return A.ok; }
#ifdef LINUX_API
static int fsr4_exposure(VkCommandBuffer cb, VkTmpRes *out) {   // the real one makes a 1x1 image of 1.0
    (void)cb;
    *out = {(VkImage)5, VK_FORMAT_R32_SFLOAT, 1, 1};
    return 1;
}
extern "C" int vk_tmp_fsr3_sdk_upscale(VkCommandBuffer cb, const VkTmpRes *color, const VkTmpRes *depth,
                                       const VkTmpRes *mv, const VkTmpRes *out, float jx, float jy, int reset,
                                       float frame_ms, float znear, float zfar, float fov_y, int hdr, float sharpness) {
    (void)cb, (void)color, (void)depth, (void)mv, (void)out, (void)jx, (void)jy, (void)reset, (void)frame_ms;
    (void)znear, (void)zfar, (void)fov_y, (void)hdr, (void)sharpness;
    return 0;
}
#else
#undef __linux__
#endif
#include "api.inc"
static ffxContext dispatched;
static uint32_t states[5];   // the state the last dispatch gave its colour, depth, vectors, exposure and output
static ffxReturnCode_t fake_dispatch(ffxContext *c, const ffxApiHeader *h) {
    const ffxDispatchDescUpscale *d = (const ffxDispatchDescUpscale *)h;
    states[0] = d->color.state, states[1] = d->depth.state, states[2] = d->motionVectors.state;
    states[3] = d->exposure.resource ? d->exposure.state : 0, states[4] = d->output.state;
    dispatched = *c;
    return FFX_API_RETURN_OK;
}
static void upscale(int fsr4) {
    VkTmpRes color = {(VkImage)1, VK_FORMAT_R16G16B16A16_SFLOAT, 1280, 720},
             depth = {(VkImage)2, VK_FORMAT_R32_SFLOAT, 1280, 720},
             mv = {(VkImage)3, VK_FORMAT_R16G16_SFLOAT, 1280, 720},
             out = {(VkImage)4, VK_FORMAT_R16G16B16A16_SFLOAT, 2560, 1440};
    dispatched = nullptr;
    auto *up = fsr4 ? vk_tmp_fsr4_upscale : vk_tmp_ffx_upscale;   // the same signature
    int ok = up(nullptr, &color, &depth, &mv, &out, .25f, -.25f, 0, 16.7f, .1f, 1000.f, 1.f, 0, .2f);
    printf("%s ok %d ctx %llx version %llu made %d\n", fsr4 ? "fsr4" : "fsr3", ok,
           (unsigned long long)(intptr_t)dispatched, ok ? (unsigned long long)U.c[U.cur].version : 0ull, created);
}
#endif

int main(int argc, char **argv) {
    (void)argc;
    A.create = fake_create, A.destroy = fake_destroy, A.query = fake_query;
    if (!strcmp(argv[1], "cache")) {
        frame(1280, 720, 1920, 1080, 0);   // made
        frame(1280, 720, 1920, 1080, 0);   // the same
        frame(960, 540, 1920, 1080, 0);    // dynamic resolution, smaller: the same
        frame(1600, 900, 1920, 1080, 0);   // larger than it was made for: another
        frame(1280, 720, 1920, 1080, 0);   // the first again (fits 1600x900 too: the first match)
        frame(1280, 720, 1920, 1080, 1);   // HDR: another
        printf("deferred %d\n", ndeferred);
        frame(640, 360, 1280, 720, 0);     // a fourth: the least used goes (slot 1, the 1600x900 one)
        printf("deferred %d arg %llx\n", ndeferred, (unsigned long long)(intptr_t)((Doomed *)deferred_arg)->ctx);
        deferred_fn(deferred_arg);
        printf("destroyed %d\n", destroyed);
    } else if (!strcmp(argv[1], "refuse")) {
        frame(1280, 720, 1280, 720, 0);   // a good one first: a refused one must not leave it current
        refuse = 1;
        for (int i = 0; i < 6; i++) frame(1280, 720, 1920, 1080, 0);
        refuse = 0;
        frame(1280, 720, 1920, 1080, 0);
    } else if (!strcmp(argv[1], "backend")) {
        frame(1280, 720, 1920, 1080, 0);
        printf("backend %llu\n", (unsigned long long)last_backend);
        A.legacy = 1;
        frame(1280, 720, 2560, 1440, 0);
        printf("backend %llu\n", (unsigned long long)last_backend);
    } else if (!strcmp(argv[1], "vram")) {
        vram_bytes = (uint64_t)atoll(argv[2]);
        frame(1280, 720, 1920, 1080, 0);
    } else if (!strcmp(argv[1], "message")) {
        message(FFX_API_MESSAGE_TYPE_ERROR, L"bad \x00e9t\x00e9");
        message(FFX_API_MESSAGE_TYPE_WARNING, L"slow");
        for (int i = 0; i < 50; i++) message(FFX_API_MESSAGE_TYPE_WARNING, L"again");
        printf("logs %d\n", nlogs);
    } else if (!strcmp(argv[1], "pick")) {   // pick MAJOR NAME...: "-" stands for a null name
        const char *names[16];
        int n = 0;
        for (int i = 3; i < argc && n < 16; i++) names[n++] = strcmp(argv[i], "-") ? argv[i] : nullptr;
        printf("%d\n", ffx_pick_version(n ? names : nullptr, (uint64_t)n, (unsigned)atoi(argv[2])));
    } else if (!strcmp(argv[1], "library")) {   // the same sizes and version asked of two libraries
        FfxApi other;
        other.create = fake_create, other.destroy = other_destroy, other.query = fake_query;
        FfxApi *const order[] = {&A, &other, &A, &other};
        for (FfxApi *api : order) {
            int changed = -1;
            int ok = context_for(*api, 1280, 720, 1920, 1080, 0, 0, &changed);
            printf("%s: ok %d changed %d slot %d made %d\n", api == &A ? "first" : "second", ok, changed, U.cur, created);
        }
        int changed = -1;   // two more sizes of the first library: the second's context is the least used and goes
        context_for(A, 640, 360, 1280, 720, 0, 0, &changed);
        context_for(A, 640, 360, 1280, 720, 0, 0, &changed);
        context_for(A, 1280, 720, 1920, 1080, 0, 0, &changed);
        context_for(A, 800, 450, 1600, 900, 0, 0, &changed);
        printf("deferred %d\n", ndeferred);
        deferred_fn(deferred_arg);
        printf("destroyed by the first %d by the second %d\n", destroyed, destroyed_other);
    } else if (!strcmp(argv[1], "version")) {   // the same sizes asked for by two provider versions
        const uint64_t v[] = {0, 7, 0, 7, 7};
        for (uint64_t x : v) {
            want_version = x;
            int made = created;
            frame(1280, 720, 1920, 1080, 0);
            if (created != made) printf("backend %llu override %llu\n", (unsigned long long)last_backend,
                                        (unsigned long long)last_override);
        }
    } else if (!strcmp(argv[1], "provider")) {
        frame(1280, 720, 1920, 1080, 0);
        frame(1280, 720, 1920, 1080, 0);   // the same context: not logged again
    } else if (!strcmp(argv[1], "versions")) {   // versions MAJOR ok|fail|legacy NAME...
        list_fails = !strcmp(argv[3], "fail");
        A.legacy = !strcmp(argv[3], "legacy");
        for (int i = 4; i < argc && nlisted < 8; i++) listed[nlisted++] = argv[i];
        unsigned major = (unsigned)atoi(argv[2]);
        uint64_t first = versions_of(A, major);
        uint64_t again = versions_of(A, major);   // the answer is kept: one list per major
        printf("id %llu %llu queries %d device %d\n", (unsigned long long)first, (unsigned long long)again,
               list_queries, list_device == the_ctx.device);
    } else if (!strcmp(argv[1], "race")) {   // race MAJOR NAME...: a second thread asks during the first's query
        for (int i = 3; i < argc && nlisted < 8; i++) listed[nlisted++] = argv[i];
        unsigned major = (unsigned)atoi(argv[2]);
        list_slow_ms = 200;
        uint64_t first = 0;
        std::thread t([&] { first = versions_of(A, major); });
        wait_entered();
        uint64_t second = versions_of(A, major);
        t.join();
        printf("first %llu second %llu queries %d\n", (unsigned long long)first, (unsigned long long)second,
               list_queries);
#ifdef WITH_API
#ifndef LINUX_API
    } else if (!strcmp(argv[1], "loadrace")) {   // the menu asks whether FSR 4 runs while the replay is finding out
        A.ok = 1;
        for (int i = 2; i < argc && nlisted < 8; i++) listed[nlisted++] = argv[i];
        list_slow_ms = 200;
        int first = -1;
        std::thread t([&] { first = vk_tmp_fsr4_load(nullptr); });
        wait_entered();
        const char *why = nullptr;
        int second = vk_tmp_fsr4_load(&why);
        t.join();
        printf("first %d second %d why %s queries %d\n", first, second, why ? why : "-", list_queries);
#endif
    } else if (!strcmp(argv[1], "pins")) {   // pins NAME...: the versions the library lists; fsr4, fsr3, fsr4 again
        A.ok = 1, A.dispatch = fake_dispatch;
        for (int i = 2; i < argc && nlisted < 8; i++) listed[nlisted++] = argv[i];
        upscale(1);
        upscale(0);
        upscale(1);
    } else if (!strcmp(argv[1], "states")) {   // the states the dispatch through AMD's library gives its images
        A.ok = 1, A.dispatch = fake_dispatch;
        listed[nlisted++] = "3.1.6";
        upscale(0);
        printf("color %u depth %u vectors %u exposure %u output %u\n", states[0], states[1], states[2], states[3],
               states[4]);
#endif
#ifdef LINUX_API
    } else if (!strcmp(argv[1], "load")) {   // load LIBRARY none|DB,LINEAR [up]: what the device was made with
        fsr4_override = argv[2];
        if (strcmp(argv[3], "none")) vk_tmp_fsr4_device_caps(argv[3][0] == '1', argv[3][2] == '1');
        const char *why = nullptr;
        int ok = vk_tmp_fsr4_load(&why);
        printf("load %d why %s\n", ok, why ? why : "-");
        if (argc > 4) {
            VkTmpRes color = {(VkImage)1, VK_FORMAT_R16G16B16A16_SFLOAT, 1280, 720},
                     depth = {(VkImage)2, VK_FORMAT_R32_SFLOAT, 1280, 720},
                     mv = {(VkImage)3, VK_FORMAT_R16G16_SFLOAT, 1280, 720},
                     out = {(VkImage)4, VK_FORMAT_R16G16B16A16_SFLOAT, 2560, 1440};
            ok = vk_tmp_fsr4_upscale(nullptr, &color, &depth, &mv, &out, .25f, -.25f, 0, 16.7f, .1f, 1000.f, 1.f, 0,
                                     .2f);
            printf("fsr4 ok %d ctx %llx version %llu\n", ok, (unsigned long long)(intptr_t)U.ctx,
                   U.ctx ? (unsigned long long)U.c[U.cur].version : 0ull);
        }
    } else if (!strcmp(argv[1], "wants")) {   // wants ENGINE LIBRARY: the start rule of the device's two extensions
        engine_asked = atoi(argv[2]);
        fsr4_override = argv[3];
        printf("%d\n", vk_tmp_fsr4_wants_device_exts());
#endif
    } else if (!strcmp(argv[1], "chain")) {   // a library that finds its device in either backend description
        A.both_backends = 1, want_version = 7;
        frame(1280, 720, 1920, 1080, 0);
        printf("chain%s\n", chain);
#ifdef __linux__
    } else if (!strcmp(argv[1], "allowed")) {   // allowed NAME LINEAR: "-" stands for a null name
        printf("%d\n", ffx_fsr4_entry_allowed(strcmp(argv[2], "-") ? argv[2] : nullptr, atoi(argv[3])));
    } else if (!strcmp(argv[1], "find")) {   // find OVERRIDE GAME EXE CAP: "-" for none; out is checked past cap
        static char out[4096 + 8];
        size_t cap = (size_t)atoi(argv[5]);
        memset(out, 'Z', sizeof out);
        auto arg = [](const char *s) { return strcmp(s, "-") ? s : nullptr; };
        int found = fsr4_library_find(arg(argv[2]), arg(argv[3]), arg(argv[4]), out, cap, 1);
        printf("found %d %s canary %d\n", found, found ? out : "-", !memcmp(out + cap, "ZZZZZZZZ", 8));
#endif
    } else if (!strcmp(argv[1], "surface")) {
        const VkFormat f[] = {VK_FORMAT_B10G11R11_UFLOAT_PACK32, VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
                              VK_FORMAT_R32_SFLOAT, VK_FORMAT_D32_SFLOAT, VK_FORMAT_D32_SFLOAT_S8_UINT,
                              VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_A2B10G10R10_UNORM_PACK32,
                              VK_FORMAT_R8_UNORM};
        for (VkFormat x : f) printf("%u ", surface(x));
        printf("\n");
    }
    return 0;
}
"""


FLAGS = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")


def glue() -> str:
    # from the provider's table to the end of the upscale's glue: the Windows-only shader substitution starts after it
    return srccut.between(SOURCE, "struct FfxApi {", "#ifdef _WIN32\n// Diagnostic source-shader")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return srccut.build(tmp_path_factory.mktemp("ffx"), HARNESS, {"ffx.inc": glue()}, flags=FLAGS)


def api() -> str:
    # vk_temporal.c's entry points for FSR 4 and FSR 3.1, and the FSR 4 library's lookup and device rule
    names = ("int vk_tmp_fsr4_library_path(", "int vk_tmp_fsr4_wants_device_exts(", "void vk_tmp_fsr4_device_caps(")
    names += ("int vk_tmp_fsr4_load(", "int vk_tmp_ffx_upscale(", "int vk_tmp_fsr4_upscale(")
    return "".join(srccut.function(SOURCE, f'extern "C" {name}') for name in names)


@pytest.fixture(scope="module")
def api_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"ffx.inc": glue(), "api.inc": api()}
    return srccut.build(tmp_path_factory.mktemp("ffx_api"), HARNESS, cuts, flags=(*FLAGS, "-DWITH_API"))


@pytest.fixture(scope="module")
def linux_api_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not LINUX:
        pytest.skip("FSR 4's own library is looked for and loaded on Linux only")
    cuts = {"ffx.inc": glue(), "api.inc": api()}
    flags = (*FLAGS, "-DWITH_API", "-DLINUX_API")
    return srccut.build(tmp_path_factory.mktemp("ffx_linux_api"), HARNESS, cuts, flags=flags)


# A stand-in for a Linux FSR 4 library (fsr4-vk is one): the five entry points (LACKS leaves ffxDispatch out), the
# versions it lists (NAMES, may be none), a create that prints the types of the descriptions chained to it (REFUSE
# refuses it), a dispatch that prints the state it is told each image is in. The layouts and type values are the
# harness's stand-ins'.
FAKE = r"""
#include <stdint.h>
#include <stdio.h>
typedef struct H { uint64_t type; struct H *pNext; } H;
typedef struct {
    H header;
    uint64_t createDescType;
    void *device;
    uint64_t *outputCount, *versionIds;
    const char **versionNames;
} Versions;
typedef struct { H header; uint64_t versionId; const char *versionName; } Provider;
typedef struct { void *resource; uint32_t description[8], state; } Resource;
typedef struct { H header; void *commandList; Resource color, depth, motionVectors, exposure, output; } Upscale;
static const char *names[] = {NAMES NULL};
uint32_t ffxCreateContext(void **ctx, H *desc, const void *alloc) {
    static int n;
    (void)alloc;
    printf("create");
    for (H *p = desc->pNext; p; p = p->pNext) printf(" %llu", (unsigned long long)p->type);
    printf("\n");
#ifdef REFUSE
    return 1;
#endif
    *ctx = (void *)(intptr_t)(0x200 + n++);
    return 0;
}
uint32_t ffxDestroyContext(void **ctx, const void *alloc) { (void)ctx, (void)alloc; return 0; }
uint32_t ffxConfigure(void **ctx, const H *desc) { (void)ctx, (void)desc; return 0; }
uint32_t ffxQuery(void **ctx, H *h) {
    (void)ctx;
    if (h->type == 10) {
        Versions *q = (Versions *)h;
        uint64_t n = 0;
        while (names[n]) n++;
        if (q->versionIds || q->versionNames) {
            if (n > *q->outputCount) n = *q->outputCount;
            for (uint64_t i = 0; i < n; i++) {
                if (q->versionIds) q->versionIds[i] = 1000 + i;
                if (q->versionNames) q->versionNames[i] = names[i];
            }
        }
        *q->outputCount = n;
        return 0;
    }
    if (h->type == 12) {
        Provider *q = (Provider *)h;
        q->versionId = 4010001, q->versionName = "fake 4.1.1";
        return 0;
    }
    return 1;
}
#ifndef LACKS
uint32_t ffxDispatch(void **ctx, const H *desc) {   // the state it was told each image is in
    const Upscale *d = (const Upscale *)desc;
    (void)ctx;
    printf("dispatch color %u depth %u vectors %u exposure %u output %u\n", d->color.state, d->depth.state,
           d->motionVectors.state, d->exposure.resource ? d->exposure.state : 0, d->output.state);
    return 0;
}
#endif
"""

FAKES = {
    "full": ['-DNAMES="4.1.1 Vulkan Auto", "4.1.1 Vulkan FP8", "4.1.1 Vulkan INT8",'],
    "fp8": ['-DNAMES="4.1.1 Vulkan FP8",'],
    "lacks": ['-DNAMES="4.1.1 Vulkan Auto",', "-DLACKS"],
    "empty": ["-DNAMES="],
    "only3": ['-DNAMES="3.1.6",'],
    "refuse": ['-DNAMES="4.1.1 Vulkan Auto",', "-DREFUSE"],
}


@pytest.fixture(scope="module")
def fakes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not LINUX:
        pytest.skip("FSR 4's own library is looked for and loaded on Linux only")
    tmp = tmp_path_factory.mktemp("fsr4_fakes")
    (tmp / "fake.c").write_text(FAKE, encoding="utf-8")
    for name, defs in FAKES.items():
        cmd = [srccut.compiler(), "-shared", "-fPIC", *defs, str(tmp / "fake.c"), "-o", str(tmp / f"{name}.so")]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
    (tmp / "broken.so").write_text("not a library\n", encoding="utf-8")
    return tmp


def run(exe: Path, *args: str) -> list[str]:
    """The program's lines without the two a made context always logs (its sizes, its provider)."""
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    made = ("log ffx: FSR upscaling context", "log ffx[sr]: selected provider")
    return [line for line in r.stdout.splitlines() if not line.startswith(made)]


def test_contexts_kept_per_output_and_hdr(exe: Path) -> None:
    assert run(exe, "cache") == [
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 1",
        "1280x720->1920x1080: ok 1 changed 0 slot 0 ctx 100 made 1",
        "960x540->1920x1080: ok 1 changed 0 slot 0 ctx 100 made 1",
        "1600x900->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 2",
        "1280x720->1920x1080 hdr: ok 1 changed 1 slot 2 ctx 102 made 3",
        "deferred 0",
        "640x360->1280x720: ok 1 changed 1 slot 1 ctx 103 made 4",
        "deferred 1 arg 101",  # to the completion thread, not destroyed under the recording
        "destroyed 1",
    ]


def test_a_refused_context_is_no_context(exe: Path) -> None:
    out = run(exe, "refuse")
    assert out[:3] == [
        "1280x720->1280x720: ok 1 changed 1 slot 0 ctx 100 made 1",
        "log ffx: upscaling context 1280x720 -> 1920x1080 could not be created (1)",
        "1280x720->1920x1080: ok 0 changed 1 slot 1 ctx 0 made 1",
    ]
    assert sum(line.startswith("log ffx: upscaling context") for line in out) == 4
    assert out[-1] == "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2"


def test_the_older_library_gets_the_deprecated_backend(exe: Path) -> None:
    out = run(exe, "backend")
    assert out[1] == "backend 2" and out[3] == "backend 3"  # BACKEND_VK, then BACKEND_VK_DEPRECATED


# The spec's version table, one row each: the entry of the wanted major with the greatest (minor, patch) as numbers,
# the first of equals; a name that does not start with N.N.N has no version ("-" is a null name).
@pytest.mark.parametrize(
    ("major", "names", "picked"),
    [
        (4, ["4.1.2", "3.1.6"], 0),
        (3, ["4.1.2", "3.1.6"], 1),
        (4, ["4.0.2", "4.1.2", "4.1.0"], 1),
        (4, ["4.1.1", "4.1.2"], 1),  # the same minor: the patch decides, wherever it is listed
        (4, ["4.1.2", "4.1.1"], 0),
        (4, ["4.1.1 Vulkan Auto", "4.1.1 Vulkan FP8", "4.1.1 Vulkan INT8"], 0),
        (4, ["4.1.1 Vulkan INT8", "4.1.1 Vulkan Auto"], 0),
        (4, ["3.1.6", "3.1.4"], -1),
        (3, ["4.1.2"], -1),
        (4, [], -1),
        (3, [], -1),
        (4, ["", "FSR", "4", "4.x.1", "-"], -1),
        (4, ["4.10.0", "4.9.9"], 0),
        (4, ["4.9.9", "4.10.0"], 1),
        (4, ["-", "4.1.2"], 1),
        (4, ["14.1.2", "40.1.2"], -1),
        (4, ["4.1.2beta", "4.1.2"], 0),
    ],
)
def test_version_pick(exe: Path, major: int, names: list[str], picked: int) -> None:
    assert run(exe, "pick", str(major), *names) == [str(picked)]


def test_another_provider_version_is_another_context(exe: Path) -> None:
    # fsr3 and fsr4 at the same sizes: two contexts, the pin chained after the backend; a live change back and forth
    # reuses each and says the context changed, so the dispatch resets the history (Review Focus 2)
    assert run(exe, "version") == [
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 1",
        "backend 2 override 0",
        "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "backend 2 override 7",
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 2",
        "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "1280x720->1920x1080: ok 1 changed 0 slot 1 ctx 101 made 2",
    ]


def test_another_library_is_another_context_and_destroys_its_own(exe: Path) -> None:
    # Linux's fsr4 (its own library) and an API fsr3 share the three slots: the same sizes and pin of another library
    # are another context, and the one evicted is destroyed by the library that made it, not by the other's entry point
    assert run(exe, "library") == [
        "first: ok 1 changed 1 slot 0 made 1",
        "second: ok 1 changed 1 slot 1 made 2",
        "first: ok 1 changed 1 slot 0 made 2",
        "second: ok 1 changed 1 slot 1 made 2",
        "deferred 1",
        "destroyed by the first 0 by the second 1",
    ]


def test_the_log_names_the_provider(exe: Path) -> None:
    r = srccut.run(exe, "provider")  # one context made, then reused: one line
    assert [line for line in r.stdout.splitlines() if "selected provider" in line] == [
        "log ffx[sr]: selected provider fake 3.1.6 (id 3010006)"
    ]


@pytest.mark.parametrize(
    ("args", "lines"),
    [
        # the 3.x of a list with both, asked once (count, then ids and names) with the device of vk_ctx()
        (
            ("3", "ok", "4.1.2", "3.1.6"),
            ["log ffx[sr]: the library offers 4.1.2, 3.1.6: 3.x is 3.1.6 (id 1001)", "id 1001 1001 queries 2 device 1"],
        ),
        (
            ("4", "ok", "4.1.2", "3.1.6"),
            [
                "log ffx[fsr4]: the library offers 4.1.2, 3.1.6: 4.x is 4.1.2 (id 1000)",
                "id 1000 1000 queries 2 device 1",
            ],
        ),
        # none of that major, nothing listed, or the list refused: 0, the library's own choice (fsr3 as before)
        (("4", "ok", "3.1.6"), ["log ffx[fsr4]: the library offers 3.1.6: no 4.x", "id 0 0 queries 2 device 1"]),
        (("3", "ok"), ["log ffx[sr]: the library lists no upscaler version", "id 0 0 queries 1 device 1"]),
        (("3", "fail", "3.1.6"), ["log ffx[sr]: the library lists no upscaler version", "id 0 0 queries 1 device 1"]),
        # amd_fidelityfx_vk.dll, the older single library: not asked
        (("3", "legacy", "3.1.6"), ["id 0 0 queries 0 device 0"]),
    ],
)
def test_versions_of_a_library(exe: Path, args: tuple[str, ...], lines: list[str]) -> None:
    assert run(exe, "versions", *args) == lines


# The menu's thread and the replay's both ask. The second, arriving while the first is inside the library's query, gets
# the first's answer and the library is asked once (count, then ids and names). Before, "asked" was set ahead of the
# id: the second read 0, the context was made unpinned and fsr4 settled on FSR 3.1 (review of #1173).
@pytest.mark.parametrize(("major", "id_"), [("4", 1000), ("3", 1001)])
def test_a_second_thread_gets_the_first_ones_version(exe: Path, major: str, id_: int) -> None:
    out = run(exe, "race", major, "4.1.2", "3.1.6")
    assert out[-1] == f"first {id_} second {id_} queries 2"
    assert len([x for x in out if "the library offers" in x]) == 1


@pytest.mark.parametrize(
    ("names", "said"),
    [
        (("4.1.2", "3.1.6"), "first 1 second 1 why - queries 2"),
        (("3.1.6",), "first 0 second 0 why no FSR 4 for this GPU queries 2"),  # the reason too, whole
    ],
)
def test_a_second_thread_gets_the_first_ones_answer_on_fsr4(api_exe: Path, names: tuple[str, ...], said: str) -> None:
    out = run(api_exe, "loadrace", *names)
    assert out[-1] == said
    assert len([x for x in out if "the library offers" in x]) == 1


@pytest.mark.parametrize(
    ("used", "said"),
    [(0, ""), (3 << 20, ", 3 MiB of VRAM"), ((3 << 20) + (1 << 19), ", 4 MiB of VRAM"), (700 << 10, ", 1 MiB of VRAM")],
)
def test_vram_in_mib(exe: Path, used: int, said: str) -> None:
    r = srccut.run(exe, "vram", str(used))
    assert f"log ffx: FSR upscaling context 1280x720 -> 1920x1080{said}\n" in r.stdout


def test_messages_ascii_and_capped(exe: Path) -> None:
    out = run(exe, "message")
    assert out[:2] == ["log ffx: error: bad ?t?", "log ffx: warning: slow"]
    assert out[-1] == "logs 40"


def test_surface_formats(exe: Path) -> None:
    # R11G11B10F, RGBA16F, RG16F, R32F three times (the depth as R32F, D32, D32S8), RGBA8, sRGB, RGB10A2, unknown
    assert run(exe, "surface") == ["1 2 3 4 4 4 5 6 7 0 "]


@pytest.mark.parametrize(
    ("names", "lines"),
    [
        # a library with both: fsr4 on the 4.x, fsr3 on the 3.x, two contexts of the same sizes, each kept
        (
            ("4.1.2", "3.1.6"),
            [
                "fsr4 ok 1 ctx 100 version 1000 made 1",
                "fsr3 ok 1 ctx 101 version 1001 made 2",
                "fsr4 ok 1 ctx 100 version 1000 made 2",
            ],
        ),
        # no 4.x for this GPU: fsr4 makes no context and says why once (vk_temporal.c puts FSR 3.1 in its place)
        (
            ("3.1.6",),
            [
                "log ffx[fsr4]: AMD's library offers no FSR 4 for this GPU",
                "fsr4 ok 0 ctx 0 version 0 made 0",
                "fsr3 ok 1 ctx 100 version 1000 made 1",
                "fsr4 ok 0 ctx 0 version 0 made 1",
            ],
        ),
    ],
)
def test_fsr4_and_fsr3_each_pin_their_version(api_exe: Path, names: tuple[str, ...], lines: list[str]) -> None:
    listed = ("log ffx[sr]: the library offers", "log ffx[fsr4]: the library offers")  # versions_of's own lines
    assert [x for x in run(api_exe, "pins", *names) if not x.startswith(listed)] == lines


# AMD's library is told each image is in COMMON (1), GENERAL to it, and gets no exposure image (0), as before FSR 4:
# only fsr4-vk, which checks the states and wants an exposure, is told otherwise
# (test_fsr4_on_linux_pins_its_4x_and_chains_both_descriptions).
def test_amds_library_is_told_the_images_are_common(api_exe: Path) -> None:
    assert run(api_exe, "states")[-1] == "color 1 depth 1 vectors 1 exposure 0 output 1"


# An entry whose name contains "Vulkan" is a community build's (fsr4-vk): it needs linear compute derivatives unless
# its name contains "FP8", either compared without regard to case; a name without "Vulkan" (another library, a null
# one) keeps its library's own checks. The names are the two builds' own lists: 4.1.1's, then 4.1.2's (08/12/2026),
# whose names no longer end in the kind ("4.1.2 Vulkan INT8 (experimental)").
@pytest.mark.skipif(not LINUX, reason="a rule of Linux's FSR 4 library only")
@pytest.mark.parametrize(
    ("name", "linear", "allowed"),
    [
        ("4.1.1 Vulkan Auto", 0, 0),
        ("4.1.1 Vulkan INT8", 0, 0),
        ("4.1.2 Vulkan INT8", 0, 0),
        ("4.1.1 Vulkan FP8", 0, 1),
        ("4.1.1 Vulkan Auto", 1, 1),
        ("4.1.2 Vulkan (auto, model chosen per device)", 0, 0),
        ("4.1.2 Vulkan INT8 (experimental)", 0, 0),
        ("4.1.2 Vulkan (reference id, model chosen per device)", 0, 0),
        ("4.1.2 Vulkan FP8 (experimental)", 0, 1),
        ("4.1.2 Vulkan (auto, model chosen per device)", 1, 1),
        ("4.1.2 Vulkan INT8 (experimental)", 1, 1),
        ("4.1.2 Vulkan (reference id, model chosen per device)", 1, 1),
        ("4.1.2 Vulkan FP8 (experimental)", 1, 1),
        ("4.1.2", 0, 1),
        ("-", 0, 1),
        ("4.1.2 VULKAN fp8", 0, 1),  # without regard to case
        ("4.1.2 vulkan auto", 0, 0),
    ],
)
def test_fsr4_entry_allowed(exe: Path, name: str, linear: int, allowed: int) -> None:
    assert run(exe, "allowed", name, str(linear)) == [str(allowed)]


def test_a_library_that_finds_its_device_in_either_description_gets_both(exe: Path) -> None:
    # BACKEND_VK (2), BACKEND_VK_DEPRECATED (3), then the pin (11): a Linux FSR 4 library reads the older one
    assert run(exe, "chain")[-1] == "chain 2 3 11"


def find(exe: Path, override: str, game: Path | str, own: Path | str, cap: int = 4096) -> list[str]:
    return run(exe, "find", override, str(game), str(own), str(cap))


@pytest.mark.skipif(not LINUX, reason="FSR 4's own library is looked for on Linux only")
@pytest.mark.parametrize(
    ("override", "have", "found", "said"),
    [
        ("own", ("game",), "own", []),  # the override wins
        ("relative", ("game",), "game", ["log ffx[fsr4]: MKW_FSR4_LIBRARY=lib/x.so is not an absolute path: not used"]),
        ("missing", ("game",), "game", ["log ffx[fsr4]: MKW_FSR4_LIBRARY={tmp}/none.so: no such file: not used"]),
        ("-", ("game", "exe"), "game", []),  # the game folder before mkw's
        ("-", ("exe",), "exe", []),
        ("-", (), None, ["log ffx[fsr4]: no " + LIB + " in the game folder ({tmp}/game) or mkw's ({tmp}/exe)"]),
    ],
)
def test_the_library_lookup(
    exe: Path, tmp_path: Path, override: str, have: tuple[str, ...], found: str | None, said: list[str]
) -> None:
    for d in ("game", "exe"):
        (tmp_path / d).mkdir()
    for d in have:
        (tmp_path / d / LIB).write_bytes(b"")
    (tmp_path / "own.so").write_bytes(b"")
    arg = {"own": str(tmp_path / "own.so"), "relative": "lib/x.so", "missing": str(tmp_path / "none.so")}
    want = str(tmp_path / "own.so") if found == "own" else str(tmp_path / found / LIB) if found else "-"
    lines = [x.format(tmp=tmp_path) for x in said] + [f"found {int(found is not None)} {want} canary 1"]
    assert find(exe, arg.get(override, override), tmp_path / "game", tmp_path / "exe") == lines


@pytest.mark.skipif(not LINUX, reason="FSR 4's own library is looked for on Linux only")
def test_a_path_too_long_is_skipped_without_writing_past_it(exe: Path, tmp_path: Path) -> None:
    # Review Focus 4: the game folder's path does not fit, mkw's does: said, and the next folder is used; then a buffer
    # neither fits: none, and nothing written past it
    game, own = tmp_path / ("g" * 64), tmp_path / "exe"
    for d in (game, own):
        d.mkdir()
        (d / LIB).write_bytes(b"")
    cap = len(str(own / LIB)) + 1
    assert find(exe, "-", game, own, cap) == [
        f"log ffx[fsr4]: {game}/{LIB} is longer than the {cap - 1} bytes kept for it: not looked at",
        f"found 1 {own / LIB} canary 1",
    ]
    out = find(exe, str(own / LIB), game, own, 8)
    assert out[-1] == "found 0 - canary 1"
    assert len([x for x in out if "bytes kept for it" in x]) == 3  # the override, the game folder, mkw's


def load(exe: Path, fakes: Path, lib: str, caps: str, *more: str) -> list[str]:
    path = str(fakes / f"{lib}.so")
    return [x.replace(path, "LIB") for x in run(exe, "load", path, caps, *more)]


LISTED = "log ffx[fsr4]: the library offers 4.1.1 Vulkan Auto, 4.1.1 Vulkan FP8, 4.1.1 Vulkan INT8: 4.x is "


@pytest.mark.parametrize(
    ("lib", "caps", "lines"),
    [
        # fsr4-vk's three entries on a device made with descriptor buffers and linear derivatives: Auto
        ("full", "1,1", ["log ffx[fsr4]: LIB loaded", LISTED + "4.1.1 Vulkan Auto (id 1000)", "load 1 why -"]),
        # without linear derivatives Auto is refused up front, not swapped for FP8 (the spec's rule)
        (
            "full",
            "1,0",
            [
                "log ffx[fsr4]: LIB loaded",
                LISTED + "4.1.1 Vulkan Auto (id 1000)",
                "log ffx[fsr4]: 4.1.1 Vulkan Auto needs linear compute derivatives, which this device was made without",
                "load 0 why no compute derivatives",
            ],
        ),
        (
            "fp8",
            "1,0",
            [
                "log ffx[fsr4]: LIB loaded",
                "log ffx[fsr4]: the library offers 4.1.1 Vulkan FP8: 4.x is 4.1.1 Vulkan FP8 (id 1000)",
                "load 1 why -",
            ],
        ),
        # Review Focus 3: fsr4 chosen after the start, the device made without what the library needs
        (
            "full",
            "none",
            [
                "log ffx[fsr4]: LIB loaded",
                "log ffx[fsr4]: MKW_TEMPORAL was not fsr4 when the device was made: FSR 4 from the next start",
                "load 0 why next start",
            ],
        ),
        # Review Focus 5: an entry point missing, or nothing listed, or no 4.x: no FSR 4 (FSR 3.1 stays)
        (
            "lacks",
            "1,1",
            ["log ffx[fsr4]: LIB lacks one or more of the five API entry points", "load 0 why no library"],
        ),
        (
            "empty",
            "1,1",
            [
                "log ffx[fsr4]: LIB loaded",
                "log ffx[fsr4]: the library lists no upscaler version",
                "log ffx[fsr4]: LIB offers no FSR 4 for this GPU",
                "load 0 why no FSR 4 for this GPU",
            ],
        ),
        (
            "only3",
            "1,1",
            [
                "log ffx[fsr4]: LIB loaded",
                "log ffx[fsr4]: the library offers 3.1.6: no 4.x",
                "log ffx[fsr4]: LIB offers no FSR 4 for this GPU",
                "load 0 why no FSR 4 for this GPU",
            ],
        ),
    ],
)
def test_what_the_library_offers(linux_api_exe: Path, fakes: Path, lib: str, caps: str, lines: list[str]) -> None:
    assert load(linux_api_exe, fakes, lib, caps) == lines


def test_a_file_that_is_no_library(linux_api_exe: Path, fakes: Path) -> None:
    out = load(linux_api_exe, fakes, "broken", "1,1")
    assert out[0].startswith("log ffx[fsr4]: LIB could not be loaded (") and out[1:] == ["load 0 why no library"]


# fsr4-vk 4.1.1 checks the state it is told each image is in, against how it uses it: COMPUTE_READ (4) for what it
# reads, UNORDERED_ACCESS (2) for what it writes. It refused COMMON for both ("FSR4 Vulkan dispatch rejected:
# unsupported output resource ... expected ... state=UNORDERED_ACCESS(0x2)", then "unsupported color resource ...
# state=COMPUTE_READ(0x4)"), then a dispatch without an exposure image ("unsupported exposure resource: present=no"),
# --probe-fsr4 on RADV, 08/12/2026: it is given one, read as the other inputs are.
def test_fsr4_on_linux_pins_its_4x_and_chains_both_descriptions(linux_api_exe: Path, fakes: Path) -> None:
    assert load(linux_api_exe, fakes, "full", "1,1", "up")[3:] == [
        "create 2 3 11",  # BACKEND_VK, BACKEND_VK_DEPRECATED, the pin
        "dispatch color 4 depth 4 vectors 4 exposure 4 output 2",
        "fsr4 ok 1 ctx 200 version 1000",
    ]


@pytest.mark.parametrize(
    ("caps", "said"),
    [
        ("0,1", ["log ffx[fsr4]: the context was refused: this GPU's driver lacks VK_EXT_descriptor_buffer"]),
        ("1,1", []),  # the extension was on: the library's own message (fpMessage) says why
    ],
)
def test_a_refused_fsr4_context_says_what_is_missing(
    linux_api_exe: Path, fakes: Path, caps: str, said: list[str]
) -> None:
    out = load(linux_api_exe, fakes, "refuse", caps, "up")
    assert out[3:] == [
        "create 2 3 11",
        "log ffx: upscaling context 1280x720 -> 2560x1440 could not be created (1)",
        *said,
        "fsr4 ok 0 ctx 0 version 0",
    ]


@pytest.mark.parametrize(("engine", "lib", "wants"), [(3, "full", 1), (2, "full", 0), (0, "full", 0), (3, "none", 0)])
def test_the_start_rule_of_the_two_extensions(
    linux_api_exe: Path, fakes: Path, engine: int, lib: str, wants: int
) -> None:
    # Linux, MKW_TEMPORAL fsr4 at the start, the library file found: nobody else gets a device feature (anti-goal)
    assert run(linux_api_exe, "wants", str(engine), str(fakes / f"{lib}.so"))[-1] == str(wants)
