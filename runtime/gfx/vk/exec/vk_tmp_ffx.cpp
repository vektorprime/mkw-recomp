// AMD FSR 3.1 upscaling for vk_temporal.c through AMD's FidelityFX API library, loaded at run time from the
// executable's folder: amd_fidelityfx_loader_vk.dll (FidelityFX SDK 2.x, with its upscaler provider
// amd_fidelityfx_upscaler_vk.dll beside it), else the older single amd_fidelityfx_vk.dll. The API's headers are in
// third_party/ffx_sdk (MIT, AMD). One context per render and output size and provider version;
// FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION lets the game's dynamic resolution change the render size below the context's
// without a new one. The library is asked which upscaler versions it can run here, and fsr3 is pinned to the newest 3.x
// (versions_of, ffxOverrideVersion); the log names the provider each context got.
//
// FSR 4 (fsr4) is the same API pinned to the newest 4.x: on Windows the library above (FidelityFX SDK 2.4.0 carries FSR
// Upscaling 4.1.2 for Vulkan); on Linux, where AMD publishes no library, the player's own amd_fidelityfx_upscaler_vk.so
// (F: vk_tmp_fsr4_library_path says where it is looked for), which finds its device in the older backend description
// and needs the device extensions vk_device.c enables when fsr4 is asked for at the start.
//
// The inputs are vk_temporal.c's: the tonemapped scene (perceptual colour, so FFX_UPSCALE_FLAG_NON_LINEAR_COLOR_SRGB
// unless the game draws HDR), the D32 depth (0 near, 1 far), and the motion vectors in render pixels from this frame to
// the last. Every image of the replay stays in VK_IMAGE_LAYOUT_GENERAL, which FFX calls the common state.
#ifdef _WIN32
#include <windows.h>
#include "ffx_game_field_spv.h"
#endif
#if defined(__linux__)
#include <dlfcn.h>
#include <limits.h>
#include <unistd.h>
#endif
#include <atomic>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ffx_api.h"
#include "ffx_upscale.h"
#include "ffx_framegeneration.h"
#include "vk/ffx_api_vk.h"

extern "C" {
#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "platform.h"
#include "vk.h"
#include "vk_temporal.h"
}

#if defined(__linux__)
// Linux: the FSR 3 upscaler of the FidelityFX SDK built into the runtime (vk_tmp_fsr3_sdk.cpp), AMD's API library
// being Windows only. Frame generation stays unavailable there.
extern "C" int vk_tmp_fsr3_sdk_load(void);
extern "C" int vk_tmp_fsr3_sdk_upscale(VkCommandBuffer cb, const VkTmpRes *color, const VkTmpRes *depth,
                                       const VkTmpRes *mv, const VkTmpRes *out, float jx, float jy, int reset,
                                       float frame_ms, float znear, float zfar, float fov_y, int hdr, float sharpness);
extern "C" void vk_tmp_fsr3_sdk_shutdown(void);
#endif

namespace {

struct FfxApi {
    void *lib = nullptr;
    PfnFfxCreateContext create = nullptr;
    PfnFfxDestroyContext destroy = nullptr;
    PfnFfxConfigure configure = nullptr;
    PfnFfxQuery query = nullptr;
    PfnFfxDispatch dispatch = nullptr;
    int tried = 0, ok = 0, legacy = 0;   // legacy: amd_fidelityfx_vk.dll, which takes the deprecated backend descriptor
    // a Linux FSR 4 library (fsr4-vk is one) finds its device in the deprecated backend description: both are chained
    int both_backends = 0;
    // The state the upscale's images are said to be in: each is in GENERAL (vk_temporal.c), which AMD's library takes
    // as COMMON. fsr4-vk 4.1.1 and 4.1.2 check them against how they use each: they refuse COMMON ("FSR4 Vulkan
    // dispatch rejected: unsupported output resource ... expected ... state=UNORDERED_ACCESS", then "unsupported color
    // resource ... expected ... state=COMPUTE_READ", --probe-fsr4 on RADV, 08/12/2026), so F says those.
    uint32_t read_state = FFX_API_RESOURCE_STATE_COMMON, write_state = FFX_API_RESOURCE_STATE_COMMON;
    char path[1024] = {};
    // the upscaler version the library offers for one major (versions_of): asked once, its id and name kept
    struct Pick {
        std::atomic<int> asked{0};   // set once id and name are stored: the menu and the replay both ask
        uint64_t id = 0;   // 0: none of that major, or the list could not be read
        char name[64] = {};
    } pick[2];   // 3.x [0] and 4.x [1]
};
FfxApi A;   // the upscaler provider, and the standard frame-generation provider
// One asker at a time of a library's version list (versions_of) and of whether FSR 4 can run (vk_tmp_fsr4_load): the
// menu's thread (vk_tmp_menu_state) and the replay's (engine_in_use, the upscale) both reach them. Each answer is
// published only when it is whole; before, a second thread arriving during the first's query read "asked, none" and
// the race kept FSR 3.1 where FSR 4 runs (review of #1173). Fsr4Lock is taken first when both are.
PlatMutex PickLock = PLAT_MUTEX_INIT, Fsr4Lock = PLAT_MUTEX_INIT;
#ifdef _WIN32
FfxApi B;   // opt-in MKW_FFX_FG_LIBRARY provider for frame generation only
#endif

// ", N MiB of VRAM" for a context's log line, from the provider's own count (q: its GPU memory usage query, which
// writes *u), or "" when it does not answer. #880: on a 4 GB card the upscaler and frame generation filled the VRAM.
void vram_of(const FfxApi &api, ffxContext *ctx, ffxQueryDescHeader *q, const FfxApiEffectMemoryUsage &u, char *out,
             size_t n) {
    *out = 0;
    if (api.query && api.query(ctx, q) == FFX_API_RETURN_OK && u.totalUsageInBytes)
        snprintf(out, n, ", %llu MiB of VRAM", (unsigned long long)((u.totalUsageInBytes + (1u << 19)) >> 20));
}

// a few contexts at once, as vk_temporal.c keeps DLSS features: the game's upscale writes the output texture itself in
// some frames, of another size than the screen target
struct Ctx {
    FfxApi *api = nullptr;   // the library that made it, and destroys it: A, or F on Linux (fsr4)
    ffxContext ctx = nullptr;
    uint32_t mw = 0, mh = 0, ow = 0, oh = 0;
    int hdr = -1;
    uint64_t version = 0;   // the provider version pinned at its creation (0: the library's choice)
    uint64_t used = 0;
};
struct {
    Ctx c[3];
    int cur = 0, failed = 0;
    uint64_t tick = 0;
    ffxContext ctx = nullptr;   // the current one's
} U;

void message(uint32_t type, const wchar_t *msg) {
    char s[512];
    size_t n = 0;
    for (; msg && msg[n] && n < sizeof s - 1; n++) s[n] = msg[n] < 128 ? (char)msg[n] : '?';
    s[n] = 0;
    static int told;
    if (told++ < 40) rt_log("ffx: %s %s", type == FFX_API_MESSAGE_TYPE_ERROR ? "error:" : "warning:", s);
}

uint32_t surface(VkFormat f) {
    switch (f) {
    case VK_FORMAT_B10G11R11_UFLOAT_PACK32: return FFX_API_SURFACE_FORMAT_R11G11B10_FLOAT;
    case VK_FORMAT_R16G16B16A16_SFLOAT: return FFX_API_SURFACE_FORMAT_R16G16B16A16_FLOAT;
    case VK_FORMAT_R16G16_SFLOAT: return FFX_API_SURFACE_FORMAT_R16G16_FLOAT;
    case VK_FORMAT_R32_SFLOAT:   // the depth as plain R32F (vk_temporal.c R.zs)
    case VK_FORMAT_D32_SFLOAT:
    case VK_FORMAT_D32_SFLOAT_S8_UINT: return FFX_API_SURFACE_FORMAT_R32_FLOAT;
    case VK_FORMAT_R8G8B8A8_UNORM: return FFX_API_SURFACE_FORMAT_R8G8B8A8_UNORM;
    case VK_FORMAT_R8G8B8A8_SRGB: return FFX_API_SURFACE_FORMAT_R8G8B8A8_SRGB;
    case VK_FORMAT_A2B10G10R10_UNORM_PACK32: return FFX_API_SURFACE_FORMAT_R10G10B10A2_UNORM;
    default: return FFX_API_SURFACE_FORMAT_UNKNOWN;
    }
}

FfxApiResource res(const VkTmpRes *r, int write, uint32_t state = FFX_API_RESOURCE_STATE_COMMON) {
    FfxApiResourceDescription d = {};
    d.type = FFX_API_RESOURCE_TYPE_TEXTURE2D;
    d.format = surface(r->format);
    d.width = r->w, d.height = r->h, d.depth = 1, d.mipCount = 1;
    d.flags = FFX_API_RESOURCE_FLAGS_NONE;
    d.usage = write ? FFX_API_RESOURCE_USAGE_UAV : FFX_API_RESOURCE_USAGE_READ_ONLY;
    return ffxApiGetResourceVK((void *)r->image, d, state);
}

// A context the completion thread destroys, with the library that made it (vk_tmp_defer passes one pointer).
struct Doomed {
    FfxApi *api;
    ffxContext ctx;
};
void ctx_destroy(void *p) {   // completion thread
    Doomed *d = (Doomed *)p;
    d->api->destroy(&d->ctx, nullptr);
    free(d);
}

void destroy_ctx() {
    vkDeviceWaitIdle(vk_ctx()->device);
    for (auto &c : U.c)
        if (c.ctx) c.api->destroy(&c.ctx, nullptr), c.ctx = nullptr;
    U.ctx = nullptr;
}

// The version at the start of a provider's name: AMD's names begin with it ("3.1.6", "4.1.2", fsr4-vk's
// "4.1.1 Vulkan Auto"), so "N.N.N" is read there and what follows the third number is not. 0 when the name has none.
// A part longer than 9 digits counts as none: no version has one, and refusing it keeps the number from wrapping.
int ffx_version_of(const char *s, unsigned v[3]) {
    if (!s) return 0;
    for (int k = 0; k < 3; k++) {
        if (*s < '0' || *s > '9') return 0;
        unsigned n = 0;
        for (int digits = 0; *s >= '0' && *s <= '9'; s++) {
            if (++digits > 9) return 0;
            n = n * 10 + (unsigned)(*s - '0');
        }
        v[k] = n;
        if (k < 2 && *s++ != '.') return 0;
    }
    return 1;
}

// The entry of the wanted major with the greatest (minor, patch), compared as numbers (4.10 above 4.9); -1 when none.
// Among equal versions the first listed stays: a library lists its "Auto" entry before its model-specific ones (fsr4-vk
// lists Auto, FP8, INT8), and Auto is the one that chooses the model for the GPU. Pure: no globals, no logging.
int ffx_pick_version(const char *const *names, uint64_t count, unsigned major) {
    int best = -1;
    unsigned bv[3] = {0, 0, 0};
    for (uint64_t i = 0; names && i < count && i < 0x7fffffff; i++) {
        unsigned v[3];
        if (!ffx_version_of(names[i], v) || v[0] != major) continue;
        if (best < 0 || v[1] > bv[1] || (v[1] == bv[1] && v[2] > bv[2]))
            best = (int)i, bv[0] = v[0], bv[1] = v[1], bv[2] = v[2];
    }
    return best;
}

// The id of the upscaler version api offers for major (3 or 4), asked once and kept with its name; 0 when the list
// cannot be read, is empty or has none of that major: the context is then made without a pin, as before. The list is
// what the library can run on this GPU (ffxQueryDescGetVersions takes the device). Not asked of the older single
// library (legacy), which predates the version list. An id of 0 stands for "none": AMD's ids are not 0 (0 is the
// invalid id of FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION). At most 32 entries are looked at: a library lists a
// handful (fsr4-vk three, SDK 2.4.0's loader one per upscaler it carries).
uint64_t versions_ask(FfxApi &api, unsigned major) {   // the asking itself, under PickLock (versions_of)
    FfxApi::Pick &p = api.pick[major == 4];
    if (api.legacy || !api.query) return 0;
    const char *tag = major == 4 ? "ffx[fsr4]" : "ffx[sr]";
    const VkCtx *c = vk_ctx();
    VkDeviceContext dev = {};
    dev.vkDevice = c->device, dev.vkPhysicalDevice = c->phys, dev.vkDeviceProcAddr = vkGetDeviceProcAddr;
    uint64_t n = 0, ids[32] = {};
    const char *names[32] = {};
    ffxQueryDescGetVersions q = {};
    q.header.type = FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
    q.createDescType = FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE;
    q.device = &dev;
    q.outputCount = &n;   // 0 in, the count out
    if (api.query(nullptr, &q.header) == FFX_API_RETURN_OK && n) {
        if (n > 32) n = 32;
        q.versionIds = ids, q.versionNames = names;
        if (api.query(nullptr, &q.header) != FFX_API_RETURN_OK) n = 0;
    }
    if (n > 32) n = 32;
    if (!n) {
        rt_log("%s: the library lists no upscaler version", tag);
        return 0;
    }
    char list[512];
    size_t len = 0;
    list[0] = 0;
    for (uint64_t i = 0; i < n && len < sizeof list; i++)
        len += (size_t)snprintf(list + len, sizeof list - len, "%s%s", i ? ", " : "", names[i] ? names[i] : "?");
    int k = ffx_pick_version(names, n, major);
    if (k < 0) {
        rt_log("%s: the library offers %s: no %u.x", tag, list, major);
        return 0;
    }
    p.id = ids[k];
    snprintf(p.name, sizeof p.name, "%s", names[k]);
    rt_log("%s: the library offers %s: %u.x is %s (id %llu)", tag, list, major, p.name, (unsigned long long)p.id);
    return p.id;
}

uint64_t versions_of(FfxApi &api, unsigned major) {
    FfxApi::Pick &p = api.pick[major == 4];
    if (p.asked.load(std::memory_order_acquire)) return p.id;   // every frame's path: no lock
    plat_mutex_lock(&PickLock);
    if (!p.asked.load(std::memory_order_relaxed)) {
        versions_ask(api, major);   // leaves p.id and p.name
        p.asked.store(1, std::memory_order_release);
    }
    uint64_t id = p.id;
    plat_mutex_unlock(&PickLock);
    return id;
}

// api: the library to make it with (A, or F for Linux's fsr4). version_id: the provider version to pin (versions_of),
// 0 for the library's own choice. Both are part of the key, so a live change between fsr3 and fsr4 makes (or finds)
// the other version's context and resets the history; the two can live at once in one library (the SDK allows several
// contexts).
int context_for(FfxApi &api, uint32_t mw, uint32_t mh, uint32_t ow, uint32_t oh, int hdr, uint64_t version_id,
                int *changed) {
    U.tick++;
    for (int i = 0; i < 3; i++) {
        Ctx &x = U.c[i];
        if (x.ctx && x.api == &api && x.ow == ow && x.oh == oh && mw <= x.mw && mh <= x.mh && x.hdr == hdr &&
            x.version == version_id) {
            *changed = i != U.cur;
            U.cur = i, x.used = U.tick, U.ctx = x.ctx;
            return 1;
        }
    }
    int pick = 0;
    for (int i = 0; i < 3; i++) {
        if (!U.c[i].ctx) { pick = i; break; }
        if (U.c[i].used < U.c[pick].used) pick = i;
    }
    if (U.c[pick].ctx) {   // the least used one goes once the GPU is done with the submission being recorded
        Doomed *d = (Doomed *)malloc(sizeof *d);
        if (d) {
            d->api = U.c[pick].api, d->ctx = U.c[pick].ctx;
            vk_tmp_defer(ctx_destroy, d);
        } else {   // not destroyed now: the submission being recorded may still use it
            rt_log("ffx: no memory to destroy an upscaling context later: it is kept until the end");
        }
        U.c[pick].ctx = nullptr;
    }
    U.cur = pick, *changed = 1;
    const VkCtx *c = vk_ctx();
    ffxCreateContextDescUpscale d = {};
    d.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE;
    d.flags = FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION | (hdr ? FFX_UPSCALE_ENABLE_HIGH_DYNAMIC_RANGE : 0);
    d.maxRenderSize = {mw, mh};
    d.maxUpscaleSize = {ow, oh};
    d.fpMessage = message;
    ffxCreateBackendVKDesc be = {};
    ffxCreateBackendVKDesc_DEPRECATED old = {};
    old.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK_DEPRECATED;
    old.vkDevice = c->device, old.vkPhysicalDevice = c->phys, old.vkDeviceProcAddr = vkGetDeviceProcAddr;
    be.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK;
    be.deviceContext.vkDevice = c->device, be.deviceContext.vkPhysicalDevice = c->phys;
    be.deviceContext.vkDeviceProcAddr = vkGetDeviceProcAddr;
    // the older single library reads the deprecated description only; a Linux FSR 4 library both, the current first
    ffxApiHeader *last = api.legacy ? &old.header : &be.header;
    d.header.pNext = last;
    if (api.both_backends && !api.legacy) be.header.pNext = &old.header, last = &old.header;
    ffxOverrideVersion pin = {};
    if (version_id) {   // after the backend descriptions, which the library reads first
        pin.header.type = FFX_API_DESC_TYPE_OVERRIDE_VERSION, pin.versionId = version_id;
        last->pNext = &pin.header;
    }
    Ctx &x = U.c[pick];
    ffxReturnCode_t r = api.create(&x.ctx, &d.header, nullptr);
    if (r != FFX_API_RETURN_OK) {
        x.ctx = nullptr, U.ctx = nullptr;
        if (U.failed++ < 4) rt_log("ffx: upscaling context %ux%u -> %ux%u could not be created (%u)", mw, mh, ow, oh, r);
        return 0;
    }
    x.api = &api, x.mw = mw, x.mh = mh, x.ow = ow, x.oh = oh, x.hdr = hdr, x.version = version_id, x.used = U.tick;
    U.ctx = x.ctx;
    FfxApiEffectMemoryUsage mem = {};
    ffxQueryDescUpscaleGetGPUMemoryUsage q = {};
    q.header.type = FFX_API_QUERY_DESC_TYPE_UPSCALE_GPU_MEMORY_USAGE, q.gpuMemoryUsageUpscaler = &mem;
    char vram[48];
    vram_of(api, &x.ctx, &q.header, mem, vram, sizeof vram);
    rt_log("ffx: FSR upscaling context %ux%u -> %ux%u%s%s", mw, mh, ow, oh, hdr ? ", HDR" : "", vram);
    // the version the library really runs, pinned or not: nothing else in the log says which (FSR 3.1 or 4)
    ffxQueryGetProviderVersion pv = {};
    pv.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
    if (api.query && api.query(&x.ctx, &pv.header) == FFX_API_RETURN_OK)
        rt_log("ffx[sr]: selected provider %s (id %llu)", pv.versionName ? pv.versionName : "unnamed",
               (unsigned long long)pv.versionId);
    return 1;
}

// One upscale through api (A, or F for Linux's fsr4), pinned to version (versions_of; 0: the library's choice): the
// context for these sizes, then the dispatch into out. fsr3 and fsr4 hand it the same inputs, jitter and sharpness;
// exposure, for a library that wants one (fsr4-vk), else none. 0 when the context is refused or the dispatch fails.
int upscale_pinned(FfxApi &api, uint64_t version, VkCommandBuffer cb, const VkTmpRes *color, const VkTmpRes *depth,
                   const VkTmpRes *mv, const VkTmpRes *out, float jx, float jy, int reset, float frame_ms, float znear,
                   float zfar, float fov_y, int hdr, float sharpness, const VkTmpRes *exposure = nullptr) {
    int changed = 0;
    if (!context_for(api, color->w, color->h, out->w, out->h, hdr, version, &changed)) return 0;
    if (changed) reset = 1;
    ffxDispatchDescUpscale d = {};
    d.header.type = FFX_API_DISPATCH_DESC_TYPE_UPSCALE;
    d.commandList = (void *)cb;
    d.color = res(color, 0, api.read_state);
    d.depth = res(depth, 0, api.read_state);
    d.motionVectors = res(mv, 0, api.read_state);
    d.output = res(out, 1, api.write_state);
    if (exposure) d.exposure = res(exposure, 0, api.read_state);
    d.jitterOffset = {jx, jy};
    d.motionVectorScale = {1.0f, 1.0f};
    d.renderSize = {color->w, color->h};
    d.upscaleSize = {out->w, out->h};
    d.enableSharpening = sharpness > 0;
    d.sharpness = sharpness > 1 ? 1.f : sharpness;
    d.frameTimeDelta = frame_ms;
    d.preExposure = 1.0f;
    d.reset = reset != 0;
    d.cameraNear = znear;
    d.cameraFar = zfar;
    d.cameraFovAngleVertical = fov_y;
    // Same metre-scale camera/depth units as frame generation below (Mario's body spans about 1.74 units).
    d.viewSpaceToMetersFactor = 1.0f;
    d.flags = hdr ? 0 : FFX_UPSCALE_FLAG_NON_LINEAR_COLOR_SRGB;
    ffxReturnCode_t r = api.dispatch(&U.c[U.cur].ctx, &d.header);
    if (r != FFX_API_RETURN_OK) {
        if (U.failed++ < 4) rt_log("ffx: upscale dispatch failed (%u)", r);
        return 0;
    }
    return 1;
}

#if defined(__linux__)
// Whether word is in s, ASCII letters compared without regard to case
static int has_word(const char *s, const char *word) {
    auto low = [](char c) { return c >= 'A' && c <= 'Z' ? (char)(c - 'A' + 'a') : c; };
    for (; *s; s++) {
        size_t i = 0;
        while (word[i] && low(s[i]) == low(word[i])) i++;
        if (!word[i]) return 1;
    }
    return 0;
}

// Whether the FSR 4 entry picked (its name, from the library's list) may run on this device (Linux: Windows' FSR 4 is
// AMD's own library, which makes no such demand on the device). A name with "Vulkan" in it is a community build's
// (fsr4-vk: 4.1.1 lists "4.1.1 Vulkan Auto", "... INT8", "... FP8"; 4.1.2 "4.1.2 Vulkan (auto, model chosen per
// device)", "4.1.2 Vulkan INT8 (experimental)", "... FP8 (experimental)", "4.1.2 Vulkan (reference id, model chosen
// per device)"). Its INT8 model uses linear compute derivatives (computeDerivativeGroupLinear), and the assumption is
// that in these builds every entry but FP8 may resolve to the INT8 model (both builds' Auto did on an RX 7900 XTX,
// --probe-fsr4, 08/12/2026). So without them any such entry but one naming FP8 is refused up front and FSR 3.1 runs:
// the pick does not move on to FP8 (one rule; FP8 is for GPUs that run Auto anyway). Matched by words, not by the
// version or the whole name, so a newer build of that kind is still checked; a name without "Vulkan" (another
// library, a null one) keeps its library's own checks. Pure.
int ffx_fsr4_entry_allowed(const char *name, int linear_derivatives) {
    if (linear_derivatives || !name || !has_word(name, "vulkan")) return 1;
    return has_word(name, "fp8");
}

// Linux's FSR 4: AMD publishes no library for Linux, so it is the player's own amd_fidelityfx_upscaler_vk.so, a Vulkan
// build that exports the FidelityFX API's five entry points (fsr4-vk is one). fsr3 stays the compiled-in SDK (A).
FfxApi F;
// What the device was made with for it (vk_device.c, vk_tmp_fsr4_device_caps), told only when the start rule held:
// descriptor buffers (the library records with them) and linear compute derivatives (ffx_fsr4_entry_allowed).
struct {
    int told, descriptor_buffer, linear;
} Caps;
const char FSR4_LIB[] = "amd_fidelityfx_upscaler_vk.so";

// Where FSR 4's library is: override (MKW_FSR4_LIBRARY, an absolute path to the file, any name), then game_dir/, then
// exe_dir/ (either may be null or empty). out gets the first that exists; 0 when none (out then empty). A relative
// override, one naming no file, or a path that does not fit cap is said (when warn) and the next is tried: nothing is
// written past cap.
int fsr4_library_find(const char *override, const char *game_dir, const char *exe_dir, char *out, size_t cap,
                      int warn) {
    if (!cap) return 0;
    *out = 0;
    if (override && *override) {
        if (*override != '/') {
            if (warn) rt_log("ffx[fsr4]: MKW_FSR4_LIBRARY=%s is not an absolute path: not used", override);
        } else if (access(override, R_OK)) {
            if (warn) rt_log("ffx[fsr4]: MKW_FSR4_LIBRARY=%s: no such file: not used", override);
        } else if (strlen(override) >= cap) {
            if (warn)
                rt_log("ffx[fsr4]: %s is longer than the %zu bytes kept for it: not looked at", override, cap - 1);
        } else {
            memcpy(out, override, strlen(override) + 1);
            return 1;
        }
    }
    const char *const dirs[] = {game_dir, exe_dir};
    for (const char *dir : dirs) {
        if (!dir || !*dir) continue;
        int n = snprintf(out, cap, "%s/%s", dir, FSR4_LIB);
        if (n < 0 || (size_t)n >= cap) {
            if (warn)
                rt_log("ffx[fsr4]: %s/%s is longer than the %zu bytes kept for it: not looked at", dir, FSR4_LIB,
                       cap - 1);
            continue;
        }
        if (!access(out, R_OK)) return 1;
    }
    *out = 0;
    if (warn)
        rt_log("ffx[fsr4]: no %s in the game folder (%s) or mkw's (%s)", FSR4_LIB, game_dir ? game_dir : "",
               exe_dir ? exe_dir : "");
    return 0;
}

// F, once: the file vk_tmp_fsr4_library_path finds, dlopen'ed, its five entry points. RTLD_LOCAL keeps its symbols
// (its own copy of the FidelityFX runtime) from meeting the compiled-in SDK's. The handle is never closed: the driver
// may keep pipelines made from its code until the end.
int fsr4_library_load() {
    if (F.tried) return F.ok;
    F.tried = 1;
    if (!vk_tmp_fsr4_library_path(F.path, sizeof F.path)) return 0;
    void *m = dlopen(F.path, RTLD_NOW | RTLD_LOCAL);
    if (!m) {
        const char *e = dlerror();
        rt_log("ffx[fsr4]: %s could not be loaded (%s)", F.path, e ? e : "no reason given");
        return 0;
    }
    F.lib = m, F.both_backends = 1;
    F.read_state = FFX_API_RESOURCE_STATE_COMPUTE_READ, F.write_state = FFX_API_RESOURCE_STATE_UNORDERED_ACCESS;
    F.create = (PfnFfxCreateContext)dlsym(m, "ffxCreateContext");
    F.destroy = (PfnFfxDestroyContext)dlsym(m, "ffxDestroyContext");
    F.configure = (PfnFfxConfigure)dlsym(m, "ffxConfigure");
    F.query = (PfnFfxQuery)dlsym(m, "ffxQuery");
    F.dispatch = (PfnFfxDispatch)dlsym(m, "ffxDispatch");
    F.ok = F.create && F.destroy && F.configure && F.query && F.dispatch;
    rt_log("ffx[fsr4]: %s %s", F.path, F.ok ? "loaded" : "lacks one or more of the five API entry points");
    return F.ok;
}
#endif

#ifdef _WIN32
// Diagnostic source-shader substitution on the standard provider. Exact byte matching keeps another SDK
// version or permutation from receiving a shader with incompatible descriptors or constant-buffer layout.
struct ShaderReplacement {
    uint32_t *original = nullptr;
    const uint32_t *replacement = nullptr;
    size_t original_size = 0, replacement_size = 0;
    int tried = 0, packaged = 0;
} shader_replacement;

uint32_t *read_sdk_shader(const char *path, size_t *size) {
    if (!path || !*path) return nullptr;
    FILE *file = fopen(path, "rb");
    if (!file) return nullptr;
    fseek(file, 0, SEEK_END);
    long length = ftell(file);
    rewind(file);
    uint32_t *data = length >= 20 && length <= 2097152 && !(length % 4)
                         ? (uint32_t *)malloc((size_t)length) : nullptr;
    int ok = data && fread(data, 1, (size_t)length, file) == (size_t)length && data[0] == 0x07230203;
    fclose(file);
    if (!ok) { free(data); return nullptr; }
    *size = (size_t)length;
    return data;
}

VKAPI_ATTR VkResult VKAPI_CALL dump_fg_shader(VkDevice device, const VkShaderModuleCreateInfo *info,
                                             const VkAllocationCallbacks *allocation, VkShaderModule *module) {
    const char *directory = cfg_get("MKW_FFX_SPIRV_DUMP");
    if (directory && *directory && info && info->pCode) {
        static unsigned number;
        char path[1400];
        snprintf(path, sizeof path, "%s/ffx-%03u.spv", directory, number++);
        FILE *file = fopen(path,"wb");
        if (file) {
            size_t written = fwrite(info->pCode,1,info->codeSize,file);
            fclose(file);
            rt_log("ffx[fg]: SDK shader %s, %zu/%zu bytes",path,written,info->codeSize);
        } else rt_log("ffx[fg]: could not write diagnostic SDK shader %s",path);
    }
    auto &patch = shader_replacement;
    if (!patch.tried) {
        patch.tried = 1;
        const char *original = cfg_get("MKW_FFX_REPLACE_ORIGINAL");
        const char *replacement = cfg_get("MKW_FFX_REPLACE_SPIRV");
        patch.packaged = !original && !replacement;
        if (patch.packaged) {
            patch.replacement = ffx_game_field_spv;
            patch.replacement_size = sizeof ffx_game_field_spv;
        } else {
            patch.original = read_sdk_shader(original, &patch.original_size);
            patch.replacement = read_sdk_shader(replacement, &patch.replacement_size);
        }
        if (patch.packaged && patch.replacement) {
            // Reproducible tools/ffx output from the pinned source, patch and compiler. Reject another payload
            // even if it happens to have the same descriptor layout as the original SDK stage.
            static const uint8_t expected[32] = {
                0x1d,0x7e,0x3e,0x8d,0x3b,0x70,0x46,0x76,0x4a,0x2a,0x9f,0x98,0xf5,0xe0,0x41,0x47,
                0xbe,0xfa,0xf4,0xb0,0xea,0x4f,0x9f,0xa0,0x17,0x24,0x2f,0x98,0x24,0xaf,0x5c,0x6e};
            uint8_t digest[32];
            rt_sha256(patch.replacement, patch.replacement_size, digest);
            if (memcmp(digest, expected, sizeof digest)) {
                rt_log("ffx[fg]: packaged game-vector shader does not match the verified source build");
                patch.replacement = nullptr;
            }
        }
        if (!patch.packaged && (!patch.original || !patch.replacement))
            rt_log("ffx[fg]: source-shader substitution unavailable (both valid SPIR-V paths required)");
    }
    int match = info && patch.original && info->codeSize == patch.original_size &&
                !memcmp(info->pCode, patch.original, patch.original_size);
    if (info && patch.packaged && patch.replacement && info->codeSize == 14952) {
        // MIT SDK 7539ae8b, official 3.1.6 FP32 game-vector field: original CB256/UAV128..129 layout.
        // A different shader permutation/version remains untouched; a byte length alone is never sufficient.
        static const uint8_t expected[32] = {
            0x1e,0xc9,0xa6,0x37,0x13,0x64,0x9e,0xa0,0x50,0x35,0x06,0xf8,0x44,0xfa,0xc7,0x64,
            0x98,0x76,0x9d,0xf0,0x0c,0x45,0x2d,0x0b,0x2a,0x62,0xb0,0x7a,0xae,0x15,0x46,0xa0};
        uint8_t digest[32];
        rt_sha256(info->pCode, info->codeSize, digest);
        match = !memcmp(digest, expected, sizeof digest);
    }
    if (match && patch.replacement) {
        VkShaderModuleCreateInfo replaced = *info;
        replaced.pCode = patch.replacement, replaced.codeSize = patch.replacement_size;
        rt_log("ffx[fg]: exact source-shader substitution %zu -> %zu bytes%s", info->codeSize,
               patch.replacement_size, patch.packaged ? " (embedded still-motion priority fix)" : "");
        return vkCreateShaderModule(device, &replaced, allocation, module);
    }
    return vkCreateShaderModule(device,info,allocation,module);
}

VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL fg_device_proc(VkDevice device, const char *name) {
    if (!strcmp(name,"vkCreateShaderModule")) return (PFN_vkVoidFunction)dump_fg_shader;
    return vkGetDeviceProcAddr(device,name);
}
#endif

PFN_vkGetDeviceProcAddr fg_proc_address() {
#ifdef _WIN32
    const char *fix = cfg_get("MKW_FFX_STILL_TIE");
    if (!(fix && !strcmp(fix, "0"))) return fg_device_proc;
#endif
    return vkGetDeviceProcAddr;
}

#ifdef _WIN32
void load_api_exports(FfxApi &api, HMODULE lib) {
    api.create = (PfnFfxCreateContext)(void *)GetProcAddress(lib, "ffxCreateContext");
    api.destroy = (PfnFfxDestroyContext)(void *)GetProcAddress(lib, "ffxDestroyContext");
    api.configure = (PfnFfxConfigure)(void *)GetProcAddress(lib, "ffxConfigure");
    api.query = (PfnFfxQuery)(void *)GetProcAddress(lib, "ffxQuery");
    api.dispatch = (PfnFfxDispatch)(void *)GetProcAddress(lib, "ffxDispatch");
    api.ok = api.create && api.destroy && api.configure && api.query && api.dispatch;
}

int absolute_library_path(const char *path) {
    int drive = ((path[0] >= 'A' && path[0] <= 'Z') || (path[0] >= 'a' && path[0] <= 'z')) &&
                path[1] == ':' && (path[2] == '\\' || path[2] == '/');
    int unc = (path[0] == '\\' || path[0] == '/') && (path[1] == '\\' || path[1] == '/');
    return drive || unc;
}

FfxApi *load_explicit_fg_api(const char *override) {
    if (B.tried) return B.ok ? &B : nullptr;
    B.tried = 1;
    snprintf(B.path, sizeof B.path, "%s", override);
    if (!absolute_library_path(B.path)) {
        rt_log("ffx[fg]: explicit library %s is not an absolute path; frame generation is unavailable", B.path);
        return nullptr;
    }
    HMODULE m = LoadLibraryA(B.path);
    if (!m) {
        rt_log("ffx[fg]: explicit library %s could not be loaded (%lu); frame generation is unavailable",
               B.path, GetLastError());
        return nullptr;
    }
    B.lib = m;
    B.legacy = 0;
    load_api_exports(B, m);
    rt_log("ffx[fg]: %s %s", B.path,
           B.ok ? "loaded" : "lacks one or more of the five API entry points: frame generation is unavailable");
    return B.ok ? &B : nullptr;
}
#endif

FfxApi *fg_api() {
#if defined(__linux__)
    return nullptr;   // A stands for the built-in upscaler only (vk_tmp_ffx_load)
#endif
    const char *override = cfg_get("MKW_FFX_FG_LIBRARY");
    if (override && *override) {
#ifdef _WIN32
        return load_explicit_fg_api(override);
#else
        return nullptr;
#endif
    }
    if (!vk_tmp_ffx_load()) return nullptr;
    static int told;
    if (!told++)
        rt_log("ffx[fg]: using the upscaler API selection from %s (standard provider)", A.path);
    return &A;
}

}  // namespace

extern "C" int vk_tmp_ffx_load(void) {
    if (A.tried) return A.ok;
    A.tried = 1;
#ifdef _WIN32
    char path[MAX_PATH];
    DWORD n = GetModuleFileNameA(NULL, path, MAX_PATH);
    while (n && path[n - 1] != '\\') n--;
    static const char *const names[] = {"amd_fidelityfx_loader_vk.dll", "amd_fidelityfx_vk.dll"};
    HMODULE m = nullptr;
    const char *override = cfg_get("MKW_FFX_LIBRARY");
    if (override && *override) {
        // Isolated source-provider experiments must not replace the player's signed DLLs. Explicit override uses
        // the current backend descriptor; an invalid path fails visibly instead of silently testing the stock DLL.
        snprintf(path, sizeof path, "%s", override);
        m = LoadLibraryA(path);
        A.legacy = 0;
        if (!m) rt_log("ffx: explicit diagnostic library %s could not be loaded (%lu)", path, GetLastError());
    } else {
        for (int i = 0; i < 2 && !m; i++) {
            snprintf(path + n, MAX_PATH - n, "%s", names[i]);
            m = LoadLibraryA(path);
            A.legacy = i == 1;
        }
    }
    if (!m) {
        rt_log("ffx: neither amd_fidelityfx_loader_vk.dll nor amd_fidelityfx_vk.dll next to mkw.exe: FSR 3.1 unavailable");
        return 0;
    }
    A.lib = m;
    snprintf(A.path, sizeof A.path, "%s", path);
    load_api_exports(A, m);
    rt_log("ffx[sr]: %s %s", A.path,
           A.ok ? "loaded" : "lacks one or more of the five API entry points: FSR 3.1 unavailable");
#elif defined(__linux__)
    A.ok = vk_tmp_fsr3_sdk_load();
    snprintf(A.path, sizeof A.path, "built-in FidelityFX SDK 1.1.4");
#else
    rt_log("ffx: FSR 3.1 is only wired on Windows and Linux in this build");
#endif
    return A.ok;
}

extern "C" int vk_tmp_ffx_upscale(VkCommandBuffer cb, const VkTmpRes *color, const VkTmpRes *depth, const VkTmpRes *mv,
                                  const VkTmpRes *out, float jx, float jy, int reset, float frame_ms, float znear,
                                  float zfar, float fov_y, int hdr, float sharpness) {
    if (!A.ok) return 0;
#if defined(__linux__)
    return vk_tmp_fsr3_sdk_upscale(cb, color, depth, mv, out, jx, jy, reset, frame_ms, znear, zfar, fov_y, hdr,
                                   sharpness);
#endif
    // fsr3 runs the newest 3.x the library offers: left to itself, the library might pick its 4.x (owner's call:
    // each menu entry runs what its label says). No 3.x listed: the library's own choice, as before.
    return upscale_pinned(A, versions_of(A, 3), cb, color, depth, mv, out, jx, jy, reset, frame_ms, znear, zfar,
                          fov_y, hdr, sharpness);
}

// Where Linux's FSR 4 library is (the spec's order): MKW_FSR4_LIBRARY, the game folder, then mkw's folder; 0 when none
// (always on Windows, whose FSR 4 is fsr3's library). Callable before the device: the scene's size and the device's
// extensions depend on it. Its warnings are said once: it is asked at the start by both and again at the load.
extern "C" int vk_tmp_fsr4_library_path(char *out, size_t cap) {
#if defined(__linux__)
    static int told;
    char exe[PATH_MAX];
    if (!plat_exe_path(exe, sizeof exe)) exe[0] = 0;
    char *slash = strrchr(exe, '/');
    if (slash) *slash = 0;
    else exe[0] = 0;
    // MKW_FSR4_LIBRARY=<absolute path to the file>: FSR 4's library on Linux, for testing a build that is not in the
    // game folder; a relative path or a missing file is said and the folders are looked in
    return fsr4_library_find(cfg_get("MKW_FSR4_LIBRARY"), cfg_game_dir(), exe, out, cap, !told++);
#else
    if (cap) *out = 0;
    return 0;
#endif
}

// The start rule of the two device extensions FSR 4's Linux library needs (VK_EXT_descriptor_buffer,
// VK_KHR_compute_shader_derivatives), one answer for both so they cannot disagree: Linux, MKW_TEMPORAL fsr4 now, its
// library found. Nobody else gets a device feature switched on (vk_device.c asks before it makes the device).
extern "C" int vk_tmp_fsr4_wants_device_exts(void) {
#if defined(__linux__)
    char path[PATH_MAX];
    return vk_tmp_engine() == VK_TMP_FSR4 && vk_tmp_fsr4_library_path(path, sizeof path);
#else
    return 0;
#endif
}

// vk_device.c, once the device is made, when the start rule held: what it got (both 0 or 1). linear_derivatives: the
// extension enabled and the driver reports computeDerivativeGroupLinear.
extern "C" void vk_tmp_fsr4_device_caps(int descriptor_buffer, int linear_derivatives) {
#if defined(__linux__)
    Caps.told = 1, Caps.descriptor_buffer = descriptor_buffer != 0, Caps.linear = linear_derivatives != 0;
#else
    (void)descriptor_buffer, (void)linear_derivatives;
#endif
}

// Whether FSR 4 can run here, asked once the device exists (the library's version list takes it; asked before it: 0,
// nothing kept). Windows: fsr3's library (AMD's FidelityFX SDK 2.4.0 carries FSR Upscaling 4.1.2 for Vulkan, its
// release notes say) with a 4.x for this GPU. Linux: the player's library (F) loaded, the device made for it at the
// start (else from the next start, as DLSS), a 4.x listed, and the entry allowed on this device. Why not is logged
// once, as ffx[fsr4] lines; *why (may be null) gets a short reason the menu reads.
extern "C" int vk_tmp_fsr4_load(const char **why) {
    static std::atomic<int> known;   // set once ok and no are stored (Fsr4Lock's comment)
    static int ok;
    static const char *no;
    if (!known.load(std::memory_order_acquire)) {
        if (!vk_ctx()) {
            if (why) *why = "no device yet";
            return 0;
        }
        plat_mutex_lock(&Fsr4Lock);
        if (known.load(std::memory_order_relaxed)) {   // another thread answered while this one waited
            plat_mutex_unlock(&Fsr4Lock);
            if (why) *why = no;
            return ok;
        }
#if defined(__linux__)
        if (!fsr4_library_load()) no = "no library";
        else if (!Caps.told) {
            no = "next start";
            rt_log("ffx[fsr4]: MKW_TEMPORAL was not fsr4 when the device was made: FSR 4 from the next start");
        } else if (!versions_of(F, 4)) {
            no = "no FSR 4 for this GPU";
            rt_log("ffx[fsr4]: %s offers no FSR 4 for this GPU", F.path);
        } else if (!ffx_fsr4_entry_allowed(F.pick[1].name, Caps.linear)) {
            no = "no compute derivatives";
            rt_log("ffx[fsr4]: %s needs linear compute derivatives, which this device was made without",
                   F.pick[1].name);
        }
#else
        if (!vk_tmp_ffx_load()) {
            no = "no AMD library";
            rt_log("ffx[fsr4]: AMD's FidelityFX library did not load (above)");
        } else if (!versions_of(A, 4)) {
            no = "no FSR 4 for this GPU";
            rt_log("ffx[fsr4]: AMD's library offers no FSR 4 for this GPU");
        }
#endif
        ok = !no;
        known.store(1, std::memory_order_release);
        plat_mutex_unlock(&Fsr4Lock);
    }
    if (why) *why = no;
    return ok;
}

#if defined(__linux__)
namespace {
// fsr4-vk's exposure: a 1x1 R32F image holding 1.0, made and cleared once. fsr4-vk 4.1.1 and 4.1.2 refuse a dispatch
// without one ("unsupported exposure resource: present=no ...; expected R16_FLOAT, R32_FLOAT or R32G32B32A32_FLOAT",
// --probe-fsr4 on RADV, 08/12/2026). 1.0 is the exposure FSR 3.1 takes when given none: the colour is the tonemapped
// scene, already exposed. "cleared" is set when the clear is recorded, not when it has run: the clear is in the
// command buffer of the dispatch that first reads the image, so a submission that is dropped drops that dispatch too,
// but the frames after it would then read an image never cleared. No path drops a recorded upscale today (review of
// #1173); one that does must reset it (fsr4_exposure_destroy does, with the image).
struct {
    VkImage img = VK_NULL_HANDLE;
    VmaAllocation mem = VK_NULL_HANDLE;
    int cleared = 0;
} Exposure;

int fsr4_exposure(VkCommandBuffer cb, VkTmpRes *out) {
    if (!Exposure.img) {
        VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                                .format = VK_FORMAT_R32_SFLOAT, .extent = {1, 1, 1}, .mipLevels = 1, .arrayLayers = 1,
                                .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                                .usage = VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
                                         VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                                .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
        VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
        if (vmaCreateImage(vk_ctx()->vma, &ci, &ai, &Exposure.img, &Exposure.mem, NULL) != VK_SUCCESS) {
            Exposure.img = VK_NULL_HANDLE, Exposure.mem = VK_NULL_HANDLE;
            rt_log("ffx[fsr4]: the 1x1 exposure image could not be allocated");
            return 0;
        }
        Exposure.cleared = 0;
    }
    if (!Exposure.cleared) {   // into GENERAL as every image of the upscale, 1.0, then visible to compute
        VkImageSubresourceRange range = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                                   .srcStageMask = VK_PIPELINE_STAGE_2_NONE, .srcAccessMask = VK_ACCESS_2_NONE,
                                   .dstStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT,
                                   .dstAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT,
                                   .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                                   .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                   .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .image = Exposure.img,
                                   .subresourceRange = range};
        VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                              .pImageMemoryBarriers = &b};
        vkCmdPipelineBarrier2(cb, &d);
        VkClearColorValue one = {.float32 = {1.f, 0.f, 0.f, 0.f}};
        vkCmdClearColorImage(cb, Exposure.img, VK_IMAGE_LAYOUT_GENERAL, &one, 1, &range);
        b.srcStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT, b.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        b.dstStageMask = VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, b.dstAccessMask = VK_ACCESS_2_SHADER_READ_BIT;
        b.oldLayout = VK_IMAGE_LAYOUT_GENERAL;
        vkCmdPipelineBarrier2(cb, &d);
        Exposure.cleared = 1;
    }
    *out = {Exposure.img, VK_FORMAT_R32_SFLOAT, 1, 1};
    return 1;
}

void fsr4_exposure_destroy() {   // after destroy_ctx: the device is idle
    if (Exposure.img) vmaDestroyImage(vk_ctx()->vma, Exposure.img, Exposure.mem);
    Exposure.img = VK_NULL_HANDLE, Exposure.mem = VK_NULL_HANDLE, Exposure.cleared = 0;
}
}  // namespace
#endif

// As vk_tmp_ffx_upscale, pinned to the 4.x vk_tmp_fsr4_load found. 0 when it did not run: vk_temporal.c then puts
// FSR 3.1 in its place.
extern "C" int vk_tmp_fsr4_upscale(VkCommandBuffer cb, const VkTmpRes *color, const VkTmpRes *depth, const VkTmpRes *mv,
                                   const VkTmpRes *out, float jx, float jy, int reset, float frame_ms, float znear,
                                   float zfar, float fov_y, int hdr, float sharpness) {
    if (!vk_tmp_fsr4_load(nullptr)) return 0;
#if defined(__linux__)
    VkTmpRes exposure;
    if (!fsr4_exposure(cb, &exposure)) return 0;
    int ok = upscale_pinned(F, versions_of(F, 4), cb, color, depth, mv, out, jx, jy, reset, frame_ms, znear, zfar,
                            fov_y, hdr, sharpness, &exposure);
    // a refused context on a GPU without descriptor buffers: say which (the library's own message may not)
    if (!ok && !U.ctx && !Caps.descriptor_buffer)
        rt_log("ffx[fsr4]: the context was refused: this GPU's driver lacks VK_EXT_descriptor_buffer");
    return ok;
#else
    return upscale_pinned(A, versions_of(A, 4), cb, color, depth, mv, out, jx, jy, reset, frame_ms, znear, zfar, fov_y,
                          hdr, sharpness);
#endif
}

// ---- frame generation: FSR 3.1's interpolation without its swapchain (FFX_FRAMEGENERATION_FLAG_NO_SWAPCHAIN_CONTEXT_NOTIFY):
// vk_framegen.c's present thread presents the frame like its own made ones. Each game frame: the prepare pass (depth,
// motion vectors, camera) and the generation, both into the present thread's command buffer.
namespace {
struct {
    ffxContext ctx = nullptr;
    FfxApi *api = nullptr;   // the API that created ctx, and must destroy it
    uint32_t w = 0, h = 0, rw = 0, rh = 0;
    VkFormat fmt = VK_FORMAT_UNDEFINED;
    VkImage flat_depth = VK_NULL_HANDLE;
    VmaAllocation flat_alloc = VK_NULL_HANDLE;
    uint32_t flat_log_w = 0, flat_log_h = 0;
    int flat_layout = 0;
    uint64_t id = 0, last_frame = 0, evals = 0;
    int failed = 0;
} FG;

void fg_destroy() {
    if (!FG.ctx && !FG.flat_depth) return;
    FfxApi *api = FG.api;
    vk_queue_lock();   // the present thread, as vk_framegen.c ensure_images
    vkDeviceWaitIdle(vk_ctx()->device);
    if (FG.flat_depth) vmaDestroyImage(vk_ctx()->vma, FG.flat_depth, FG.flat_alloc);
    vk_queue_unlock();
    if (FG.ctx && api) api->destroy(&FG.ctx, nullptr);
    FG.ctx = nullptr, FG.api = nullptr, FG.flat_depth = VK_NULL_HANDLE, FG.flat_alloc = VK_NULL_HANDLE;
    FG.flat_log_w = FG.flat_log_h = 0, FG.flat_layout = 0;
}

int flat_depth_create(const VkCtx *c, uint32_t w, uint32_t h) {
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                            .format = VK_FORMAT_R32_SFLOAT, .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 1,
                            .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
                                     VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                            .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    if (vmaCreateImage(c->vma, &ci, &ai, &FG.flat_depth, &FG.flat_alloc, NULL) != VK_SUCCESS) {
        FG.flat_depth = VK_NULL_HANDLE, FG.flat_alloc = VK_NULL_HANDLE;
        rt_log("ffx: diagnostic flat FG depth %ux%u could not be allocated", w, h);
        return 0;
    }
    return 1;
}

void flat_depth_prepare(VkCommandBuffer cb, uint32_t w, uint32_t h) {
    VkImageSubresourceRange range = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    VkImageMemoryBarrier2 b = {
        .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
        .srcStageMask = FG.flat_layout ? VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT : VK_PIPELINE_STAGE_2_NONE,
        .srcAccessMask = FG.flat_layout ? VK_ACCESS_2_SHADER_SAMPLED_READ_BIT : VK_ACCESS_2_NONE,
        .dstStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT, .dstAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT,
        .oldLayout = FG.flat_layout ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_UNDEFINED,
        .newLayout = VK_IMAGE_LAYOUT_GENERAL, .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .image = FG.flat_depth, .subresourceRange = range};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                          .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(cb, &d);
    VkClearColorValue clear = {.float32 = {0.75f, 0.f, 0.f, 0.f}};
    vkCmdClearColorImage(cb, FG.flat_depth, VK_IMAGE_LAYOUT_GENERAL, &clear, 1, &range);
    b.srcStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT, b.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
    b.dstStageMask = VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, b.dstAccessMask = VK_ACCESS_2_SHADER_SAMPLED_READ_BIT;
    b.oldLayout = b.newLayout = VK_IMAGE_LAYOUT_GENERAL;
    vkCmdPipelineBarrier2(cb, &d);
    FG.flat_layout = 1;
    if (FG.flat_log_w != w || FG.flat_log_h != h)
        rt_log("ffx: diagnostic flat FG depth %ux%u cleared to 0.75", w, h), FG.flat_log_w = w, FG.flat_log_h = h;
}

FfxApiResource pic(const VkTmpPic *p, int write) {
    VkTmpRes r = {p->img, p->fmt, p->w, p->h};
    return res(&r, write);
}
}  // namespace

extern "C" int vk_tmp_ffx_fg(VkCommandBuffer cb, const VkTmpFgInputs *in, const VkTmpPic *bb, const VkTmpPic *hl,
                             const VkTmpPic *out) {
    const char *full_mv = cfg_get("MKW_FG_DISPLAY_MV");
    int display_mv = full_mv && strcmp(full_mv, "0") && cfg_get("MKW_FG_NVOF") && strcmp(cfg_get("MKW_FG_NVOF"), "0");
    const char *flat = cfg_get("MKW_FSR_FG_FLAT_DEPTH");
    int use_flat_depth = flat && strcmp(flat, "0");
    if (FG.failed) return 0;
    FfxApi *api = fg_api();
    if (!api) {
        FG.failed = 1;
        return 0;
    }
    const VkCtx *c = vk_ctx();
    if (FG.ctx && (FG.w != bb->w || FG.h != bb->h || FG.fmt != bb->fmt || in->w > FG.rw || in->h > FG.rh)) fg_destroy();
    if (!FG.ctx) {
        ffxCreateContextDescFrameGeneration d = {};
        d.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION;
        ffxCreateContextDescFrameGenerationVersion api_version = {};
        api_version.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION_VERSION;
        api_version.version = FFX_FRAMEGENERATION_VERSION;
        int hdr = bb->fmt != VK_FORMAT_R8G8B8A8_UNORM && bb->fmt != VK_FORMAT_R8G8B8A8_SRGB;
        d.flags = hdr ? FFX_FRAMEGENERATION_ENABLE_HIGH_DYNAMIC_RANGE : 0;
        if (display_mv) d.flags |= FFX_FRAMEGENERATION_ENABLE_DISPLAY_RESOLUTION_MOTION_VECTORS;
        d.displaySize = {bb->w, bb->h};
        // the depth and motion vectors can be larger than the picture shown: DLSS native renders the game's 1440 lines
        // also for a 1080-line screen. A context made for the picture's size alone was made again every frame
        // (in->w > FG.rw), 470 times in a 20 s race at 0.50x game speed (inst-39-own, 20/11/2026).
        uint32_t rw = in->w > bb->w ? in->w : bb->w, rh = in->h > bb->h ? in->h : bb->h;
        d.maxRenderSize = {rw, rh};
        d.backBufferFormat = surface(bb->fmt);
        ffxCreateBackendVKDesc be = {};
        ffxCreateBackendVKDesc_DEPRECATED old = {};
        if (api->legacy) {
            old.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK_DEPRECATED;
            old.vkDevice = c->device, old.vkPhysicalDevice = c->phys, old.vkDeviceProcAddr = fg_proc_address();
            api_version.header.pNext = &old.header;
        } else {
            be.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK;
            be.deviceContext.vkDevice = c->device, be.deviceContext.vkPhysicalDevice = c->phys;
            be.deviceContext.vkDeviceProcAddr = fg_proc_address();
            api_version.header.pNext = &be.header;
        }
        // SDK 2.1+ requires the application API version in the creation chain for new frame-generation APIs.
        // Keep the backend chained after it so PrepareV2's camera data is interpreted under the declared contract.
        d.header.pNext = &api_version.header;
        // under the queue lock, and finished before it is let go: FFX's backend may submit its own setup work to the
        // device's queue while it makes the context (two runs faulted on a write to address 0 at the first frame)
        vk_queue_lock();
        ffxReturnCode_t r = api->create(&FG.ctx, &d.header, nullptr);
        vkDeviceWaitIdle(c->device);
        if (r == FFX_API_RETURN_OK && use_flat_depth) flat_depth_create(c, bb->w, bb->h);
        vk_queue_unlock();
        if (r != FFX_API_RETURN_OK) {
            FG.ctx = nullptr, FG.failed = 1;
            rt_log("ffx: frame generation context %ux%u could not be created (%u): the port's own frame generation",
                   bb->w, bb->h, r);
            return 0;
        }
        FG.w = bb->w, FG.h = bb->h, FG.rw = rw, FG.rh = rh, FG.fmt = bb->fmt, FG.id = 0;
        FG.api = api;
        FfxApiEffectMemoryUsage mem = {};
        ffxQueryDescFrameGenerationGetGPUMemoryUsage q = {};
        q.header.type = FFX_API_QUERY_DESC_TYPE_FRAMEGENERATION_GPU_MEMORY_USAGE, q.gpuMemoryUsageFrameGeneration = &mem;
        char vram[48];
        vram_of(*api, &FG.ctx, &q.header, mem, vram, sizeof vram);
        rt_log("ffx[fg]: FSR 3.1 frame generation context %ux%u (render up to %ux%u)%s via %s", bb->w, bb->h, rw, rh,
               vram, api->path);
        if (api->query) {
            ffxQueryGetProviderVersion version = {};
            version.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
            if (api->query(&FG.ctx, &version.header) == FFX_API_RETURN_OK)
                rt_log("ffx[fg]: selected provider %s (id %llu)",
                       version.versionName ? version.versionName : "unnamed", (unsigned long long)version.versionId);
        }
    }
    int reset = in->reset || (FG.last_frame && in->frame != FG.last_frame + 1);
    FG.id++;
    ffxConfigureDescFrameGeneration cf = {};
    cf.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
    cf.swapChain = nullptr;
    cf.frameGenerationEnabled = true;
    cf.allowAsyncWorkloads = false;
    cf.flags = FFX_FRAMEGENERATION_FLAG_NO_SWAPCHAIN_CONTEXT_NOTIFY;
    // Opt-in SDK diagnostics expose its motion/occlusion decisions in the generated picture. Keep NO_SWAPCHAIN:
    // this port owns presentation even when inspecting the provider's debug view.
    const char *debug = cfg_get("MKW_FSR_FG_DEBUG");
    if (debug && strcmp(debug, "0")) cf.flags |= FFX_FRAMEGENERATION_FLAG_DRAW_DEBUG_VIEW;
    cf.generationRect = {0, 0, (int32_t)bb->w, (int32_t)bb->h};
    cf.frameID = FG.id;
    // the picture without the HUD (vk_tmp_fg_hudless; bb's format and size): FSR 3.1 takes the HUD from the
    // difference and keeps it out of the interpolation
    if (hl) cf.HUDLessColor = pic(hl, 0);
    ffxReturnCode_t r = api->configure(&FG.ctx, &cf.header);
    if (r != FFX_API_RETURN_OK) {
        FG.failed = 1;
        rt_log("ffx: frame generation configure failed (%u): the port's own frame generation", r);
        return 0;
    }
    ffxDispatchDescFrameGenerationPrepareV2 pr = {};
    pr.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2;
    pr.frameID = FG.id;
    pr.commandList = (void *)cb;
    pr.renderSize = {in->w, in->h};
    pr.jitterOffset = {in->jx, in->jy};
    pr.motionVectorScale = {1.0f, 1.0f};
    pr.frameTimeDelta = in->frame_ms;
    pr.reset = reset != 0;
    pr.cameraNear = in->near_;
    pr.cameraFar = in->far_;
    pr.cameraFovAngleVertical = in->fov_y;
    // Game assets use metre-scale positions (Mario's body bounds are about 1.74 units, unit bone scale), matching
    // the race depth's ~4.2-unit camera-to-driver distance. A centimetre conversion shrinks the SDK's scene by 100x.
    pr.viewSpaceToMetersFactor = 1.0f;
    // Diagnostic calibration override for comparing the former centimetre assumption against the measured units.
    const char *meters = cfg_get("MKW_FG_METERS");
    if (meters) {
        float scale = strtof(meters, nullptr);
        if (scale >= 0.0001f && scale <= 100.f) pr.viewSpaceToMetersFactor = scale;
    }
    VkTmpRes rz = {in->depth, VK_FORMAT_R32_SFLOAT, in->w, in->h},
             rm = {in->mv, VK_FORMAT_R16G16_SFLOAT, display_mv ? bb->w : in->w, display_mv ? bb->h : in->h};
    if (use_flat_depth && FG.flat_depth) flat_depth_prepare(cb, in->w, in->h), rz.image = FG.flat_depth;
    pr.depth = res(&rz, 0);
    pr.motionVectors = res(&rm, 0);
    const float *v = in->cam;
    for (int i = 0; i < 3; i++) {
        pr.cameraRight[i] = v[i], pr.cameraUp[i] = v[4 + i], pr.cameraForward[i] = -v[8 + i];
        pr.cameraPosition[i] = -(v[i] * v[3] + v[4 + i] * v[7] + v[8 + i] * v[11]);
    }
    r = api->dispatch(&FG.ctx, &pr.header);
    if (r != FFX_API_RETURN_OK) {
        if (FG.evals < 4) rt_log("ffx: frame generation prepare failed (%u)", r);
        return 0;
    }
    ffxDispatchDescFrameGeneration g = {};
    g.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION;
    g.commandList = (void *)cb;
    g.presentColor = pic(bb, 0);
    g.outputs[0] = pic(out, 1);
    g.numGeneratedFrames = 1;
    g.reset = reset != 0;
    int hdr = bb->fmt != VK_FORMAT_R8G8B8A8_UNORM && bb->fmt != VK_FORMAT_R8G8B8A8_SRGB;
    uint16_t peak = 0, white = 0;
    if (hdr) gfx_hdr_output(&peak, &white);
    g.backbufferTransferFunction = !hdr ? FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB
                                 : bb->fmt == VK_FORMAT_R16G16B16A16_SFLOAT ? FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SCRGB
                                                                          : FFX_API_BACKBUFFER_TRANSFER_FUNCTION_PQ;
    g.minMaxLuminance[0] = hdr ? 0.001f : 0.f, g.minMaxLuminance[1] = hdr ? (peak ? (float)peak : 1000.f) : 1.f;
    g.generationRect = {0, 0, (int32_t)bb->w, (int32_t)bb->h};
    g.frameID = FG.id;
    r = api->dispatch(&FG.ctx, &g.header);
    if (r != FFX_API_RETURN_OK) {
        if (FG.evals < 4) rt_log("ffx: frame generation dispatch failed (%u)", r);
        return 0;
    }
    FG.last_frame = in->frame;
    if (++FG.evals == 1 || FG.evals % 3600 == 0)
        rt_log("ffx: FSR 3.1 frame generation: %llu game frames", (unsigned long long)FG.evals);
    return 1;
}

extern "C" void vk_tmp_ffx_shutdown(void) {
#if defined(__linux__)
    vk_tmp_fsr3_sdk_shutdown();
    if (F.ok) destroy_ctx(), fsr4_exposure_destroy();   // FSR 4's contexts, the only API ones on Linux
    return;
#endif
    if (A.ok) destroy_ctx();
    fg_destroy();
}
