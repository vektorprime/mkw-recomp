"""The pipeline cache persistence of runtime/gfx/vk/pipe/vk_pipe_cache.c, the whole file built against a stand-in
Vulkan pipeline cache and real files on disk:

- a driver whose vkGetPipelineCacheData size stays unchanged after misses (AMD Windows 26.11.2 kept 135,352 KB across
  4,980 new pipelines in #1121) still writes the file when its content hash changed, and skips writing when the bytes
  are identical;
- a run whose creations all hit the cache skips both copying the driver cache blob and writing it to disk (#1140);
- in incremental mode, creations routed to P.cache (or P.delta_old after a compaction) that miss are persisted to
  pipeline-cache.bin instead of being discarded at exit and recompiled on every boot (#1121 on v0.1.25);
- autosave throttles repeated base-cache rewrites by autosave_wait_ms while keeping P.delta saves fast.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_cache.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_cache.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLAT_PATH_MAX 260
#define VK_UUID_SIZE 16
#define VK_NULL_HANDLE NULL
#define VK_SUCCESS 0
#define VK_PIPELINE_CACHE_HEADER_VERSION_ONE 1
#define VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO 17
#define VK_STRUCTURE_TYPE_PIPELINE_CREATION_FEEDBACK_CREATE_INFO 1000192000
#define VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT 1u
#define VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT 2u
#define FNV0 0xcbf29ce484222325ull
#define PLAT_PRIO_BELOW_NORMAL 0
#define PLAT_MUTEX_INIT 0

typedef int VkResult;
typedef int PlatMutex;
typedef struct PlatThread PlatThread;
typedef void *VkDevice;
typedef struct MockCache *VkPipelineCache;

typedef struct {
    uint32_t headerSize, headerVersion, vendorID, deviceID;
    uint8_t pipelineCacheUUID[VK_UUID_SIZE];
} VkPipelineCacheHeaderVersionOne;

typedef struct {
    uint32_t vendorID, deviceID;
    uint8_t pipelineCacheUUID[VK_UUID_SIZE];
} VkPhysicalDeviceProperties;

typedef struct {
    VkDevice device;
    VkPhysicalDeviceProperties props;
} VkCtx;

typedef struct {
    int sType;
    const void *pNext;
    uint32_t flags;
    size_t initialDataSize;
    const void *pInitialData;
} VkPipelineCacheCreateInfo;

typedef struct {
    uint32_t flags;
    uint64_t duration;
} VkPipelineCreationFeedback;

typedef struct {
    int sType;
    const void *pNext;
    VkPipelineCreationFeedback *pPipelineCreationFeedback;
    uint32_t pipelineStageCreationFeedbackCount;
    VkPipelineCreationFeedback *pPipelineStageCreationFeedbacks;
} VkPipelineCreationFeedbackCreateInfo;

typedef struct GfxShader { uint64_t id; } GfxShader;
typedef struct { const GfxShader *vs, *fs, *mesh; uint32_t v; } GKey;
typedef struct { uint32_t v; } ViKey;
typedef struct { const GfxShader *vs; uint32_t v; } PrKey;
typedef struct { const GfxShader *fs; uint32_t v; } FsKey;
typedef struct { uint32_t v; } FoKey;
enum { LIB_VI, LIB_PR, LIB_FS, LIB_FO };

struct MockCache {
    uint8_t data[65536];
    size_t size;
    int fixed_size;
};

static struct {
    int ready;
    VkDevice device;
    VkPipelineCache cache, delta, delta_old;
    char cache_path[PLAT_PATH_MAX * 2];
} P;

static struct { uint32_t pend_n; } K;
static VkCtx ctx = {
    .device = (VkDevice)1,
    .props = {0x1002, 0x73ff, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}},
};
static char g_game_dir[PLAT_PATH_MAX];
static uint64_t g_now_ms = 100000;
static int g_race_on = 0;
static int g_fixed_driver = 0;
static int g_copy_calls = 0;
static int g_writes_base = 0, g_writes_new = 0, g_writes_idx = 0;

static VkCtx *vk_ctx(void) { return &ctx; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static const char *cfg_game_dir(void) { return g_game_dir; }
static uint64_t plat_now_ms(void) { return g_now_ms; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_thread_background(void) {}
static void plat_thread_priority(int p) { (void)p; }
static void plat_sleep_ms(uint32_t ms) { (void)ms; }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *n, int d) {
    (void)fn; (void)arg; (void)n; (void)d; return 1;
}
static int g_threads_joined = 0;
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *n) {
    (void)n;
    fn(arg);   // the load's hash: run at once, joined below
    return (PlatThread *)(uintptr_t)1;
}
static void plat_thread_join(PlatThread *t) { (void)t; g_threads_joined++; }
static int plat_file_atomic_cleanup(const char *p) { (void)p; return 0; }
static int plat_file_sync(FILE *f) { return fflush(f) == 0; }
static void plat_file_delete(const char *p) { remove(p); }
static int race_scene_on(void) { return g_race_on; }
static void keys_flush(void) {}
static void rt_log(const char *fmt, ...) { (void)fmt; }
static uint64_t gfx_shader_spirv_fnv(const GfxShader *s) { return s ? s->id : 0; }
static uint64_t pipe_fnv(uint64_t h, const void *p, size_t n) {
    const uint8_t *b = (const uint8_t *)p;
    for (size_t i = 0; i < n; i++) h = (h ^ b[i]) * 1099511628211ull;
    return h;
}
static uint64_t XXH3_64bits(const void *p, size_t n) { return pipe_fnv(FNV0, p, n); }

static void *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long len = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (len < 0) { fclose(f); return NULL; }
    uint8_t *b = malloc((size_t)len + 1);
    *size = (uint64_t)fread(b, 1, (size_t)len, f);
    fclose(f);
    return b;
}

static int plat_file_write_atomic(const char *path, const void *d, size_t n) {
    if (strstr(path, "-new.bin")) g_writes_new++;
    else if (strstr(path, ".idx")) g_writes_idx++;
    else g_writes_base++;
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    size_t w = fwrite(d, 1, n, f);
    return fclose(f) == 0 && w == n;
}

static void init_header(struct MockCache *mc) {
    VkPipelineCacheHeaderVersionOne h = {
        sizeof h, VK_PIPELINE_CACHE_HEADER_VERSION_ONE, ctx.props.vendorID, ctx.props.deviceID, {0}
    };
    memcpy(h.pipelineCacheUUID, ctx.props.pipelineCacheUUID, VK_UUID_SIZE);
    memcpy(mc->data, &h, sizeof h);
    mc->size = sizeof h;
}

static VkResult vkCreatePipelineCache(VkDevice dev, const VkPipelineCacheCreateInfo *ci, const void *a, VkPipelineCache *out) {
    (void)dev; (void)a;
    struct MockCache *mc = calloc(1, sizeof *mc);
    mc->fixed_size = g_fixed_driver;
    if (ci->initialDataSize && ci->pInitialData && ci->initialDataSize <= sizeof mc->data) {
        memcpy(mc->data, ci->pInitialData, ci->initialDataSize);
        mc->size = ci->initialDataSize;
    } else {
        init_header(mc);
    }
    *out = mc;
    return VK_SUCCESS;
}

static VkResult vkGetPipelineCacheData(VkDevice dev, VkPipelineCache pc, size_t *sz, void *out) {
    (void)dev;
    if (!pc) return -1;
    if (!out) { *sz = pc->size; return VK_SUCCESS; }
    g_copy_calls++;
    size_t n = *sz < pc->size ? *sz : pc->size;
    memcpy(out, pc->data, n);
    *sz = n;
    return VK_SUCCESS;
}

static VkResult vkMergePipelineCaches(VkDevice dev, VkPipelineCache dst, uint32_t count, const VkPipelineCache *src) {
    (void)dev;
    for (uint32_t i = 0; i < count; i++) {
        const struct MockCache *s = src[i];
        size_t hdr = sizeof(VkPipelineCacheHeaderVersionOne);
        if (!s || s->size <= hdr) continue;
        size_t payload = s->size - hdr;
        if (dst->size + payload <= sizeof dst->data) {
            memcpy(dst->data + dst->size, s->data + hdr, payload);
            dst->size += payload;
        }
    }
    return VK_SUCCESS;
}

static void vkDestroyPipelineCache(VkDevice dev, VkPipelineCache pc, const void *a) {
    (void)dev; (void)a;
    free(pc);
}

static void mock_add_entry(VkPipelineCache pc, uint64_t tag_byte, int mutate_mode) {
    // mutate_mode: 0 = no-op (driver drops entry), 1 = append bytes (growing), 2 = overwrite in-place (fixed size)
    if (!pc || mutate_mode == 0) return;
    size_t hdr = sizeof(VkPipelineCacheHeaderVersionOne);
    if (mutate_mode == 2 && pc->size > hdr) {
        pc->data[hdr] ^= (uint8_t)(tag_byte & 0xffu);
        pc->data[pc->size - 1] = (uint8_t)(pc->data[pc->size - 1] + (uint8_t)(tag_byte & 0xffu));
        return;
    }
    if (pc->size + 8 <= sizeof pc->data) {
        memcpy(pc->data + pc->size, &tag_byte, 8);
        pc->size += 8;
    }
}

#include "cache.inc"

// Scripted driver commands via argv:
//   DIR MODE CMD...
// MODE: grow | fixed
// CMDs:
//   load                 -> cache_load(&ctx)
//   hit:ID               -> cache_for(ID), cache_built(ID, pc, valid+hit)
//   miss_grow:ID:VAL     -> cache_for(ID), append VAL to pc, cache_built(ID, pc, valid+miss)
//   miss_inplace:ID:VAL  -> cache_for(ID), mutate pc in-place with VAL, cache_built(ID, pc, valid+miss)
//   miss_noop:ID         -> cache_for(ID), don't touch pc, cache_built(ID, pc, valid+miss)
//   save                 -> cache_save()
//   compact              -> compact()
//   tick:MS              -> g_now_ms += MS; autosave_once()
//   print                -> print counters + incremental + base/new sizes
int main(int argc, char **argv) {
    snprintf(g_game_dir, sizeof g_game_dir, "%s", argv[1]);
    g_fixed_driver = strcmp(argv[2], "fixed") == 0;
    P.ready = 1;
    P.device = ctx.device;
    for (int i = 3; i < argc; i++) {
        const char *cmd = argv[i];
        if (!strcmp(cmd, "load")) {
            cache_load(&ctx);
        } else if (!strncmp(cmd, "hit:", 4)) {
            uint64_t id = strtoull(cmd + 4, NULL, 10);
            VkPipelineCache pc = cache_for(id);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT |
                                             VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT, 1};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_grow:", 10)) {
            uint64_t id = 0, val = 0;
            sscanf(cmd + 10, "%llu:%llu", (unsigned long long *)&id, (unsigned long long *)&val);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, val, 1);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_inplace:", 13)) {
            uint64_t id = 0, val = 0;
            sscanf(cmd + 13, "%llu:%llu", (unsigned long long *)&id, (unsigned long long *)&val);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, val, 2);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_noop:", 10)) {
            uint64_t id = strtoull(cmd + 10, NULL, 10);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, 0, 0);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strcmp(cmd, "save")) {
            cache_save();
        } else if (!strcmp(cmd, "compact")) {
            compact();
        } else if (!strncmp(cmd, "tick:", 5)) {
            g_now_ms += strtoull(cmd + 5, NULL, 10);
            autosave_once();
        } else if (!strcmp(cmd, "print")) {
            printf("inc=%d copies=%d wbase=%d wnew=%d widx=%d joined=%d base_sz=%zu new_sz=%zu\n",
                   incremental, g_copy_calls, g_writes_base, g_writes_new, g_writes_idx, g_threads_joined,
                   P.cache ? P.cache->size : 0, P.delta ? P.delta->size : 0);
        }
    }
    cache_destroy();
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "vk_pipe_internal.h"', 1)[1]
    return srccut.build(
        tmp_path_factory.mktemp("pipe_cache"),
        HARNESS,
        {"cache.inc": body},
        "pipe_cache",
        flags=("-std=gnu11", "-Wall", "-Werror"),
    )


def run_session(exe: Path, game_dir: Path, mode: str, *cmds: str) -> dict[str, int]:
    r = srccut.run(exe, str(game_dir), mode, *cmds, "print")
    assert r.returncode == 0, r.stderr
    line = r.stdout.strip().splitlines()[-1]
    return {k: int(v) for k, v in (tok.split("=") for tok in line.split())}


def test_fixed_size_driver_writes_when_content_changes_after_miss(exe: Path, tmp_path: Path) -> None:
    """AMD Windows (#1121): vkGetPipelineCacheData size stays unchanged after misses, but bytes change."""
    # Seed a base cache with no index (first run after upgrade, or non-incremental run)
    st1 = run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    assert st1["wbase"] == 1 and st1["widx"] == 1
    before = (tmp_path / "pipeline-cache.bin").read_bytes()
    (tmp_path / "pipeline-cache.idx").unlink()  # force non-incremental load of existing fixed-size cache

    # Second run: miss mutates bytes in-place, size stays identical to before
    st2 = run_session(exe, tmp_path, "fixed", "load", "miss_inplace:200:77", "save")
    after = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert len(after) == len(before)
    assert after != before
    assert st2["wbase"] == 1 and st2["widx"] == 1


def test_all_hits_skips_copy_and_write(exe: Path, tmp_path: Path) -> None:
    """#1140: a warm boot with 100% cache hits must not copy or rewrite the cache file."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    st = run_session(exe, tmp_path, "grow", "load", "hit:100", "save")
    assert st["inc"] == 1
    assert st["copies"] == 0
    assert st["wbase"] == 0 and st["wnew"] == 0 and st["widx"] == 0


def test_unchanged_content_after_miss_skips_disk_write(exe: Path, tmp_path: Path) -> None:
    """A miss that leaves the bytes as the file has them writes nothing, from the run's first save on.

    NVIDIA 621.47 reports 5-7 creations a run as misses of a cache whose bytes do not change: without the file's hash
    taken at load (on a thread of its own, joined before the data is freed), each run's first save rewrote 471 MB.
    """
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    st = run_session(exe, tmp_path, "fixed", "load", "miss_noop:100", "save", "miss_noop:100", "save")
    assert st["inc"] == 1
    assert st["joined"] == 1  # the cache file's hash thread (no new file yet)
    assert st["copies"] == 2  # each save after a miss copies to check the content
    assert st["wbase"] == 0 and st["wnew"] == 0


def test_incremental_base_misses_are_persisted(exe: Path, tmp_path: Path) -> None:
    """#1121 on v0.1.25: creations routed to P.cache by pipeline-cache.idx that miss must be saved back."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "miss_grow:101:22", "save")
    before = (tmp_path / "pipeline-cache.bin").read_bytes()

    # Incremental run: IDs 100 and 101 route to P.cache, miss, and compile new entries into P.cache
    st = run_session(exe, tmp_path, "grow", "load", "miss_grow:100:33", "miss_grow:101:44", "save")
    after = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert st["inc"] == 1
    assert st["wbase"] == 1 and st["wnew"] == 0
    assert len(after) > len(before)

    # Same scenario when driver replaces in-place without growing size
    before2 = after
    st2 = run_session(exe, tmp_path, "fixed", "load", "miss_inplace:100:55", "save")
    after2 = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert st2["inc"] == 1
    assert st2["wbase"] == 1
    assert len(after2) == len(before2) and after2 != before2


def test_post_compact_misses_merge_delta_old_into_base(exe: Path, tmp_path: Path) -> None:
    """After compact() moves P.delta to P.delta_old, a base miss must preserve P.delta_old's entries."""
    # Run 1: seed base cache with ID 100
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    # Run 2: add ID 200 into P.delta
    run_session(exe, tmp_path, "grow", "load", "hit:100", "miss_grow:200:22", "save")
    # Run 3: compact (P.delta -> P.delta_old), then miss on ID 200 (in P.delta_old) and ID 100 (in P.cache)
    st = run_session(
        exe,
        tmp_path,
        "grow",
        "load",
        "compact",
        "miss_grow:200:88",
        "miss_grow:100:99",
        "save",
    )
    assert st["inc"] == 1
    assert st["wbase"] == 2  # once for compact, once for save_base_cache
    blob = (tmp_path / "pipeline-cache.bin").read_bytes()
    # Both the pre-compact P.delta entry (22), the post-compact P.delta_old miss (88), and P.cache miss (99) survive
    for marker in (11, 22, 88, 99):
        assert marker.to_bytes(8, "little") in blob


def test_autosave_throttles_base_rewrites_after_initial_miss_save(exe: Path, tmp_path: Path) -> None:
    """Base misses save once on the first eligible autosave, then respect autosave_wait_ms."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    # In incremental mode: first miss saves on first tick; another miss 5 s later does not trigger another write yet;
    # 25 s later (past the 20 s minimum for a tiny cache) it saves again.
    st = run_session(
        exe,
        tmp_path,
        "grow",
        "load",
        "miss_grow:100:33",
        "tick:1000",
        "miss_grow:100:44",
        "tick:5000",
        "tick:25000",
    )
    assert st["inc"] == 1
    assert st["wbase"] == 2
