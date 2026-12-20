// The pipeline cache files: loaded at the first use, saved while the game runs (autosave) and at exit; split from
// vk_pipeline.c (see vk_pipe_internal.h).
//
// Incremental (#1140): the driver's cache data is one opaque blob, and saving it rewrote the whole file every 20 s
// while pipelines were being built (NVIDIA's 140-162 MB, 8 MB/s on the disk). Now three files sit side by side:
// pipeline-cache.bin, the cache as last compacted, loaded into P.cache and rewritten only if creations routed to it
// miss (#1121: the index named it for pipelines it lacked, after a save skipped on an unchanged size; NVIDIA 617.42 on
// 0.1.25 missed 16,221 of the 19,861 creations sent there, at every start); pipeline-cache-new.bin, what later runs
// built, loaded into P.delta, the only cache the normal autosave writes; and pipeline-cache.idx, the ids (cache_id_*:
// the creation's key with each shader named by its SPIR-V hash, stable across runs) of every pipeline and library
// either file holds, each tagged with its file. A creation whose id the index has goes to the cache that holds it, as
// before a hit; one it has not got goes to P.delta, so only the new entries are written. Nothing is merged at boot (the
// two caches are read as the one file was): when the new file passes a tenth of the cache file, the autosave thread
// merges both into a fresh cache, writes it as the cache file and starts the new file again, in the background and
// outside races. A missing or foreign index (the first run with this code, another driver) runs as before, the whole
// cache saved, and writes the index with it; the next run is incremental. A run killed before a save loses only what it
// built since the last one: the key file has those pipelines, and the next boot's prewarm builds them again.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XXH_INLINE_ALL   // header-only, as the other runtime users: the build links no xxhash library
#include <xxhash.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_pipe_internal.h"

#define COMPACT_DIVISOR 10   // the new file is merged when it passes a tenth of the cache file

static char new_path[PLAT_PATH_MAX * 2], idx_path[PLAT_PATH_MAX * 2];

// The cache file lives in the selected game folder, so every installation (the main build and each private fork) has its own:
// forks that shared build\v121's cache broke each other's runs (2026-10-22). The other two files go beside it.
static void cache_path_init(void) {
    const char *cfg_path = cfg_get("MKW_PIPELINE_CACHE");
    if (cfg_path && *cfg_path && strlen(cfg_path) < sizeof P.cache_path) strcpy(P.cache_path, cfg_path);
    else snprintf(P.cache_path, sizeof P.cache_path, "%s/pipeline-cache.bin", cfg_game_dir());
    size_t n = strlen(P.cache_path);
    if (n > 4 && !strcmp(P.cache_path + n - 4, ".bin")) n -= 4;
    snprintf(new_path, sizeof new_path, "%.*s-new.bin", (int)n, P.cache_path);
    snprintf(idx_path, sizeof idx_path, "%.*s.idx", (int)n, P.cache_path);
}

// The files' own leftovers: a run killed while saving one leaves a temporary file (plat_file_write_atomic).
static void cache_tmp_cleanup(void) {
    int n = 0;
    if (P.cache_path[0]) n = plat_file_atomic_cleanup(P.cache_path) + plat_file_atomic_cleanup(new_path) +
                             plat_file_atomic_cleanup(idx_path);
    if (n) rt_log("vk_pipeline: deleted %d unfinished cache writes of ended runs", n);
}

// ---- the index: ids with their cache in the low 2 bits (0 P.cache, 1 P.delta, 2 P.delta_old; in the file 0 or 1)

typedef struct { char magic[8]; uint32_t version, vendor, device; uint8_t uuid[VK_UUID_SIZE]; } IdxHeader;
#define IDX_VERSION 1
#define TAG_MASK 3ull

static PlatMutex idx_lock = PLAT_MUTEX_INIT;
static uint64_t *tab;                      // open addressing, 0 empty
static uint32_t tab_cap, tab_n;
static uint64_t *ids;                      // the same entries in the order they came: the file appends from ids_saved
static uint32_t ids_n, ids_cap, ids_saved;
static int incremental;                    // 1: P.cache is frozen unless misses occur, and new creations go to P.delta
static uint64_t fb_n[2], fb_hit[2];        // creations with feedback into P.cache / P.delta, and their cache hits
static uint64_t dirty[3], dirty_saved[3];  // misses (or unverified new builds) into P.cache / P.delta / P.delta_old

static uint64_t cache_hash(const void *data, size_t size) {
    uint64_t h = XXH3_64bits(data, size);
    return h ? h : 1;   // 0 means not hashed yet
}

static uint64_t id_of(uint64_t h) { return (h | 4) & ~TAG_MASK; }

static uint64_t *tab_slot(uint64_t id) {   // caller holds idx_lock; NULL only without a table
    if (!tab_cap) return NULL;
    uint32_t j = (uint32_t)(id >> 2) & (tab_cap - 1);
    while (tab[j] && (tab[j] & ~TAG_MASK) != id) j = (j + 1) & (tab_cap - 1);
    return tab + j;
}

static void id_add(uint64_t e) {   // caller holds idx_lock; e is not in the table
    if ((tab_n + 1) * 2 > tab_cap) {
        uint32_t cap = tab_cap ? tab_cap * 2 : 4096;
        uint64_t *t = calloc(cap, sizeof *t), *old = tab;
        if (!t) return;
        uint32_t old_cap = tab_cap;
        tab = t, tab_cap = cap;
        for (uint32_t i = 0; i < old_cap; i++)
            if (old[i]) *tab_slot(old[i] & ~TAG_MASK) = old[i];
        free(old);
    }
    if (ids_n == ids_cap) {
        uint32_t cap = ids_cap ? ids_cap * 2 : 4096;
        uint64_t *t = realloc(ids, cap * sizeof *t);
        if (!t) return;
        ids = t, ids_cap = cap;
    }
    *tab_slot(e & ~TAG_MASK) = e;
    tab_n++;
    ids[ids_n++] = e;
}

static IdxHeader idx_header(void) {
    const VkPhysicalDeviceProperties *p = &vk_ctx()->props;
    IdxHeader h = {{'M', 'K', 'W', '_', 'P', 'I', 'D', 'X'}, IDX_VERSION, p->vendorID, p->deviceID, {0}};
    memcpy(h.uuid, p->pipelineCacheUUID, VK_UUID_SIZE);
    return h;
}

static uint64_t file_entry(uint64_t e) { return (e & ~TAG_MASK) | ((e & TAG_MASK) == 1); }

// The whole index (n entries) in place of the file; 1 on success. Caller holds save_lock.
static int idx_rewrite(uint32_t n) {
    IdxHeader h = idx_header();
    uint8_t *buf = malloc(sizeof h + (size_t)n * 8);
    if (!buf) return 0;
    memcpy(buf, &h, sizeof h);
    plat_mutex_lock(&idx_lock);
    for (uint32_t i = 0; i < n; i++) {
        uint64_t e = file_entry(ids[i]);
        memcpy(buf + sizeof h + (size_t)i * 8, &e, 8);
    }
    plat_mutex_unlock(&idx_lock);
    int ok = plat_file_write_atomic(idx_path, buf, sizeof h + (size_t)n * 8);
    free(buf);
    return ok;
}

// Entries ids_saved..n appended to the file; 1 on success. Caller holds save_lock.
static int idx_append(uint32_t n) {
    if (n <= ids_saved) return 1;
    FILE *f = fopen(idx_path, "ab");
    int ok = f != NULL;
    plat_mutex_lock(&idx_lock);
    for (uint32_t i = ids_saved; ok && i < n; i++) {
        uint64_t e = file_entry(ids[i]);
        ok = fwrite(&e, 8, 1, f) == 1;
    }
    plat_mutex_unlock(&idx_lock);
    if (ok) ok = plat_file_sync(f);
    if (f) ok = !fclose(f) && ok;
    return ok;
}

// The index of this device and driver into the table; 0 when there is none or it is another's.
static int idx_load(void) {
    uint64_t n = 0;
    uint8_t *d = (uint8_t *)plat_file_read(idx_path, &n);
    IdxHeader h = idx_header(), f;
    int ok = d && n >= sizeof f && (memcpy(&f, d, sizeof f), !memcmp(&f, &h, sizeof f));
    for (uint64_t at = sizeof f; ok && at + 8 <= n; at += 8) {
        uint64_t e;
        memcpy(&e, d + at, 8);
        uint64_t *s = tab_slot(e & ~TAG_MASK);
        if (!s || !*s) id_add(e & (~TAG_MASK | 1));
    }
    free(d);
    ids_saved = ids_n;
    if (ok && (n - sizeof f) % 8) ids_saved = 0;   // a torn append: the next save rewrites the file
    return ok;
}

// ---- ids stable across runs: a key's bytes with each shader pointer replaced by its SPIR-V's hash

static uint64_t shader_id(const GfxShader *s) { return s ? gfx_shader_spirv_fnv(s) : 0; }

static uint64_t mix(uint64_t h, uint64_t v) { return pipe_fnv(h, &v, sizeof v); }

uint64_t cache_id_gkey(const GKey *k) {
    GKey c = *k;
    c.vs = c.fs = c.mesh = NULL;
    uint64_t h = pipe_fnv(FNV0 ^ 0x6b, &c, sizeof c);
    return mix(mix(mix(h, shader_id(k->vs)), shader_id(k->fs)), shader_id(k->mesh));
}

uint64_t cache_id_lib(int kind, const void *key) {
    union { ViKey v; PrKey p; FsKey f; FoKey o; } c;
    const GfxShader *s = NULL;
    size_t n = 0;
    switch (kind) {
    case LIB_VI: n = sizeof c.v, memcpy(&c.v, key, n); break;
    case LIB_PR: n = sizeof c.p, memcpy(&c.p, key, n), s = c.p.vs, c.p.vs = NULL; break;
    case LIB_FS: n = sizeof c.f, memcpy(&c.f, key, n), s = c.f.fs, c.f.fs = NULL; break;
    default: n = sizeof c.o, memcpy(&c.o, key, n); break;
    }
    return mix(pipe_fnv(FNV0 ^ (0x10 + (unsigned)kind), &c, n), shader_id(s));
}

uint64_t cache_id_cs(const GfxShader *cs, uint32_t first) { return mix(mix(FNV0 ^ 0x63, shader_id(cs)), first); }

// ---- the creation sites' side

VkPipelineCache cache_for(uint64_t h) {
    if (!incremental) return P.cache;
    uint64_t id = id_of(h);
    plat_mutex_lock(&idx_lock);
    uint64_t *s = tab_slot(id), e = s ? *s : 0;
    VkPipelineCache c = !e ? P.delta : (e & TAG_MASK) == 0 ? P.cache : (e & TAG_MASK) == 1 ? P.delta : P.delta_old;
    plat_mutex_unlock(&idx_lock);
    return c;
}

const void *cache_feedback(VkPipelineCreationFeedbackCreateInfo *ci, VkPipelineCreationFeedback *fb, const void *next) {
    memset(fb, 0, sizeof *fb);
    *ci = (VkPipelineCreationFeedbackCreateInfo){.sType = VK_STRUCTURE_TYPE_PIPELINE_CREATION_FEEDBACK_CREATE_INFO,
                                                 .pNext = next, .pPipelineCreationFeedback = fb};
    return ci;
}

void cache_built(uint64_t h, VkPipelineCache used, const VkPipelineCreationFeedback *fb) {
    if (!used || !P.cache_path[0]) return;
    uint64_t id = id_of(h);
    plat_mutex_lock(&idx_lock);
    uint64_t tag = used == P.cache ? 0 : used == P.delta ? 1 : 2;
    uint64_t *s = tab_slot(id);
    int is_new = !s || !*s;
    if (is_new) id_add(id | tag);
    int miss;
    if (fb && (fb->flags & VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT)) {
        int d = tag != 0;
        int hit = !!(fb->flags & VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT);
        fb_n[d]++;
        fb_hit[d] += hit;
        miss = !hit;
    } else {
        // Vulkan 1.3 makes pipeline creation feedback core; without a valid flag, treat new index entries as misses.
        miss = is_new;
    }
    if (miss) dirty[tag]++;
    plat_mutex_unlock(&idx_lock);
}

// ---- load

// A cache file's data, or NULL when it is missing, unreadable or another device's or driver's (it is dropped before
// Vulkan sees it).
static void *cache_read(const char *path, size_t *size, const VkCtx *c) {
    uint64_t n = 0;
    void *d = plat_file_read(path, &n);
    VkPipelineCacheHeaderVersionOne h;
    if (d && n > sizeof h) {
        memcpy(&h, d, sizeof h);
        if (h.headerVersion == VK_PIPELINE_CACHE_HEADER_VERSION_ONE && h.vendorID == c->props.vendorID &&
            h.deviceID == c->props.deviceID && !memcmp(h.pipelineCacheUUID, c->props.pipelineCacheUUID, VK_UUID_SIZE)) {
            *size = (size_t)n;
            return d;
        }
        rt_log("vk_pipeline: %s was written by another device or driver; starting empty", path);
    }
    free(d);
    *size = 0;
    return NULL;
}

static VkPipelineCache cache_create(const VkCtx *c, const void *data, size_t size) {
    VkPipelineCache pc = VK_NULL_HANDLE;
    VkPipelineCacheCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO, .initialDataSize = size,
                                    .pInitialData = size ? data : NULL};
    if (vkCreatePipelineCache(c->device, &ci, NULL, &pc) == VK_SUCCESS) return pc;
    ci.initialDataSize = 0, ci.pInitialData = NULL;
    return vkCreatePipelineCache(c->device, &ci, NULL, &pc) == VK_SUCCESS ? pc : VK_NULL_HANDLE;
}

// The size and content hash of each cache when it was loaded or last written. A save whose cache took no miss since
// the last one and has the same size writes nothing, without copying the data: the autosave's trigger counted pipelines
// built, cache hits included, so every boot saved the cache its prewarm had only read and every exit saved it again:
// 14 of 19 saves in six Windows runs wrote the same 415,172 KiB, each one a 405 MiB malloc, 71-159 ms of copy under the
// driver's cache lock and 309-426 ms of write and flush (23/11/2026). A size alone does not prove the content unchanged:
// AMD 26.11.2 on an RX 6600 XT reported 135,352 KB at every save while each start built the same 4,980 pipelines
// (#1121). After a miss the data is copied and its XXH3 compared with that of the file, so a cache rewritten in place
// is saved and one whose bytes did not change is not. The file is hashed at load, on a thread of its own while the
// driver parses the same bytes (404 MB: 47 ms of XXH3 on an i5-12500H, within the 250-400 ms of the read and parse):
// without that hash the first save of every run rewrote the whole 471 MB file, as NVIDIA 621.47 (RTX 4050 Laptop)
// reports 5-7 creations a run as misses of a cache whose bytes do not change (12/12/2026). Whether AMD's cache changes
// in place or drops the new entries is not measured yet; the save's line says which ("saved" or "content checked").
// Set by cache_load before the autosave thread starts, then under save_lock.
static size_t base_written, new_written, base_loaded, new_loaded;
static uint64_t base_hash, new_hash;

static size_t cache_size(VkPipelineCache pc) {
    size_t n = 0;
    return pc && vkGetPipelineCacheData(P.device, pc, &n, NULL) == VK_SUCCESS ? n : 0;
}

typedef struct { const void *data; size_t size; uint64_t hash; } HashJob;

static void hash_job(void *arg) {
    HashJob *j = arg;
    j->hash = cache_hash(j->data, j->size);
}

// A cache from a file's data and that data's hash (0 when its thread did not start): both only read the data, so the
// load takes the longer of the two rather than their sum.
static VkPipelineCache cache_create_hashed(const VkCtx *c, const void *data, size_t size, uint64_t *hash) {
    HashJob j = {data, size, 0};
    PlatThread *t = size ? plat_thread_new(hash_job, &j, "pipe cache hash") : NULL;
    VkPipelineCache pc = cache_create(c, data, size);
    if (t) plat_thread_join(t);
    *hash = j.hash;
    return pc;
}

void cache_load(VkCtx *c) {
    cache_path_init();
    cache_tmp_cleanup();
    uint64_t t0 = plat_now_ms();
    size_t size = 0;
    uint64_t h = 0;
    void *data = P.cache_path[0] ? cache_read(P.cache_path, &size, c) : NULL;
    P.cache = cache_create_hashed(c, data, size, &h);
    free(data);
    // what the driver would write now, not the file's size: it may keep the same entries in other bytes
    base_written = base_loaded = cache_size(P.cache);
    base_hash = size && base_loaded == size ? h : 0;   // the file's bytes are a baseline only if the driver keeps them
    uint64_t t1 = plat_now_ms();
    if (!P.cache_path[0] || !P.cache) return;
    incremental = size && idx_load();
    if (incremental) {
        data = cache_read(new_path, &size, c);
        P.delta = cache_create_hashed(c, data, size, &h);
        free(data);
        new_written = new_loaded = cache_size(P.delta);
        new_hash = size && new_loaded == size ? h : 0;
        incremental = P.delta != VK_NULL_HANDLE;
    }
    rt_log("vk_pipeline: cache %zu KB read in %llu ms; %s", base_loaded >> 10, (unsigned long long)(t1 - t0),
           incremental ? "" : "no index of it for this driver: saved whole this run, with its index");
    if (incremental)
        rt_log("vk_pipeline: new pipelines of earlier runs %zu KB read in %llu ms; index of %u pipelines and libraries",
               new_loaded >> 10, (unsigned long long)(plat_now_ms() - t1), ids_n);
}

// ---- save

static PlatMutex save_lock = PLAT_MUTEX_INIT;   // one cache save at a time; shutdown takes it to destroy the caches

// pc into path when its size or content changed since *written/*written_hash; 1 when the file holds it.
// Caller holds save_lock.
static int cache_write(VkPipelineCache pc, const char *path, size_t *written, uint64_t *written_hash, int has_misses,
                       const char *what) {
    size_t size = 0;
    void *data = NULL;
    uint64_t t0 = plat_now_ms();
    if (vkGetPipelineCacheData(P.device, pc, &size, NULL) != VK_SUCCESS || !size) return 0;
    if (size == *written && !has_misses) {
        rt_log("vk_pipeline: %s unchanged, %zu KB: not written (size asked in %llu ms)", what, size >> 10,
               (unsigned long long)(plat_now_ms() - t0));
        return 1;
    }
    int ok = 0;
    if ((data = malloc(size)) && vkGetPipelineCacheData(P.device, pc, &size, data) == VK_SUCCESS) {
        uint64_t t1 = plat_now_ms();
        uint64_t h = cache_hash(data, size);
        if (size == *written && *written_hash && h == *written_hash) {
            rt_log("vk_pipeline: %s unchanged, %zu KB: not written (content checked in %llu ms)", what, size >> 10,
                   (unsigned long long)(plat_now_ms() - t0));
            ok = 1;
        } else if ((ok = plat_file_write_atomic(path, data, size))) {
            *written = size;
            *written_hash = h;
            // one line per save (every 20 s at most): when and how long, against the frame times (#533)
            rt_log("vk_pipeline: %s saved, %zu KB: copy %llu ms, write %llu ms%s", what, size >> 10,
                   (unsigned long long)(t1 - t0), (unsigned long long)(plat_now_ms() - t1),
                   race_scene_on() ? " (in a race)" : "");
        } else {
            rt_log("vk_pipeline: cannot write %s", path);
        }
    }
    free(data);
    return ok;
}

// Rewrites pipeline-cache.bin after creations routed to P.cache (or P.delta_old after a compaction) missed (#1121:
// stale index after an update, driver eviction or an earlier skipped write otherwise recompiled them on every boot).
// Caller holds save_lock.
static int save_base_cache(uint64_t d0, uint64_t d2) {
    int ok = 0;
    if (!P.delta_old) {
        ok = cache_write(P.cache, P.cache_path, &base_written, &base_hash, 1, "cache (updated after misses)");
    } else {
        VkPipelineCache m = cache_create(vk_ctx(), NULL, 0);
        VkPipelineCache src[2] = {P.cache, P.delta_old};
        ok = m && vkMergePipelineCaches(P.device, m, 2, src) == VK_SUCCESS &&
             cache_write(m, P.cache_path, &base_written, &base_hash, 1, "cache (updated after misses)");
        if (m) vkDestroyPipelineCache(P.device, m, NULL);
    }
    if (ok) {
        plat_mutex_lock(&idx_lock);
        dirty_saved[0] = d0, dirty_saved[2] = d2;
        plat_mutex_unlock(&idx_lock);
    }
    return ok;
}

// Writes what changed: the new pipelines and their index entries, the base cache if creations routed to it missed
// (when save_base is set), or without an index the whole cache and the index. Any thread but the render thread. Not
// under P.lock: the driver synchronises the caches, and holding P.lock through the copy and the file write (about 60 ms
// on the 1.4.3 fight) stopped every pipeline lookup of the replay.
static void cache_save_ex(int save_delta, int save_base) {
    if (!P.ready || !P.cache || !P.cache_path[0]) return;
    plat_mutex_lock(&save_lock);
    if (P.cache) {   // else vk_pipeline_shutdown destroyed it
        plat_mutex_lock(&idx_lock);
        uint32_t n = ids_n, saved_n = ids_saved;   // entries whose creations ended before the copy: the file has them all
        uint64_t fn[2] = {fb_n[0], fb_n[1]}, fh[2] = {fb_hit[0], fb_hit[1]};
        uint64_t d0 = dirty[0], d1 = dirty[1], d2 = dirty[2];
        uint64_t s0 = dirty_saved[0], s1 = dirty_saved[1], s2 = dirty_saved[2];
        plat_mutex_unlock(&idx_lock);
        if (incremental) {
            if (save_delta && (n != saved_n || d1 != s1)) {
                if (cache_write(P.delta, new_path, &new_written, &new_hash, d1 != s1, "new pipelines")) {
                    int idx_ok = idx_append(n);
                    plat_mutex_lock(&idx_lock);
                    dirty_saved[1] = d1;
                    if (idx_ok) ids_saved = n;
                    plat_mutex_unlock(&idx_lock);
                }
            }
            if (save_base && (d0 != s0 || d2 != s2)) save_base_cache(d0, d2);
        } else if (cache_write(P.cache, P.cache_path, &base_written, &base_hash, d0 != s0, "cache")) {
            int idx_ok = n != saved_n && idx_rewrite(n);
            plat_mutex_lock(&idx_lock);
            dirty_saved[0] = d0;
            if (idx_ok) ids_saved = n;
            plat_mutex_unlock(&idx_lock);
        }
        if (fn[0] + fn[1])
            rt_log("vk_pipeline: cache hits of this run's creations: %llu of %llu in the cache file's, %llu of %llu "
                   "in the new pipelines'", (unsigned long long)fh[0], (unsigned long long)fn[0],
                   (unsigned long long)fh[1], (unsigned long long)fn[1]);
    }
    plat_mutex_unlock(&save_lock);
}

void cache_save(void) { cache_save_ex(1, 1); }

// The cache file and the new pipelines merged into a fresh cache and written as the cache file; P.delta starts again
// empty and the index names the cache file for everything it had. Once a run, on the autosave thread, when the new
// file passed a tenth of the cache file. P.cache is not the merge's target: vkMergePipelineCaches wants its target
// synchronised by the caller, and the game's threads create pipelines with P.cache meanwhile.
static void compact(void) {
    VkCtx *c = vk_ctx();
    plat_mutex_lock(&save_lock);
    VkPipelineCache m = P.cache && P.delta ? cache_create(c, NULL, 0) : VK_NULL_HANDLE;
    VkPipelineCache fresh = m ? cache_create(c, NULL, 0) : VK_NULL_HANDLE;
    plat_mutex_lock(&idx_lock);
    uint32_t n = ids_n;
    uint64_t d0 = dirty[0], d1 = dirty[1];
    plat_mutex_unlock(&idx_lock);
    uint64_t t0 = plat_now_ms();
    VkPipelineCache src[2] = {P.cache, P.delta};
    size_t merged = 0;
    uint64_t merged_hash = 0;
    int ok = fresh && vkMergePipelineCaches(P.device, m, 2, src) == VK_SUCCESS &&
             cache_write(m, P.cache_path, &merged, &merged_hash, 1, "cache compacted (with the new pipelines)");
    if (ok) {
        plat_mutex_lock(&idx_lock);
        for (uint32_t i = 0; i < n; i++) {   // those of P.delta are in the file now; this run finds them in delta_old
            if ((ids[i] & TAG_MASK) != 1) continue;
            ids[i] = (ids[i] & ~TAG_MASK) | 2;
            *tab_slot(ids[i] & ~TAG_MASK) = ids[i];
        }
        dirty[2] = dirty[1], dirty[1] = 0;
        dirty_saved[0] = d0, dirty_saved[1] = 0, dirty_saved[2] = d1;
        P.delta_old = P.delta, P.delta = fresh, fresh = VK_NULL_HANDLE;
        plat_mutex_unlock(&idx_lock);
        base_written = merged, base_hash = merged_hash, new_written = 0, new_hash = 0;
        // the index before the new file goes: a run killed between them finds its entries in the cache file
        if (idx_rewrite(n)) {
            plat_mutex_lock(&idx_lock);
            ids_saved = n;
            plat_mutex_unlock(&idx_lock);
            plat_file_delete(new_path);
        }
        rt_log("vk_pipeline: cache and new pipelines merged in %llu ms; the new pipelines start again",
               (unsigned long long)(plat_now_ms() - t0));
    }
    if (m) vkDestroyPipelineCache(P.device, m, NULL);
    if (fresh) vkDestroyPipelineCache(P.device, fresh, NULL);
    plat_mutex_unlock(&save_lock);
}

// The time between saves for a cache last written at `written` bytes: `ivl_ms`, or longer so the rewrites of the whole
// file average at most AUTOSAVE_BYTES_PER_S. A safety net now that only the new pipelines are written (they pass a
// few MB only before a compaction); without an index, a whole cache of 140-162 MB was rewritten every 20 s (#1140).
#define AUTOSAVE_BYTES_PER_S (512u << 10)
static uint64_t autosave_wait_ms(size_t written, uint64_t ivl_ms) {
    uint64_t by_size = (uint64_t)written * 1000 / AUTOSAVE_BYTES_PER_S;
    return by_size > ivl_ms ? by_size : ivl_ms;
}

// The game never shuts the device down (boot.c and the window end the process), so the caches are saved while it
// runs: at most every 20 s (longer for a large file), outside races, and only when this run created pipelines or
// libraries the index has not got, or missed a cache the index named for them (cache hits do not count). The cache file,
// rewritten whole after such misses, has its own wait by its size. New pipeline keys are appended every 2 s.
static void autosave_once(void) {
    static uint64_t last_ms, last_base_ms, last_keys;
    static int compacted;
    if (!P.ready) return;
    uint64_t now = plat_now_ms();
    if (*(volatile uint32_t *)&K.pend_n && now - last_keys >= 2000) last_keys = now, keys_flush();
    // MKW_PIPE_AUTOSAVE_S (perf-deck, default 20; 0 = never while running): each save copies the driver cache
    // (92 MB on the Deck after a few races) under the driver's cache lock and writes it out, ~1 s hitches there.
    static int64_t ivl = -1;
    if (ivl < 0) {
        const char *e = cfg_get("MKW_PIPE_AUTOSAVE_S");
        char *end = NULL;
        long s = e && *e ? strtol(e, &end, 10) : 20;
        if (e && *e && (*end || s < 0)) {   // atoi made a typo ("off") mean 0, the save turned off silently
            rt_log("vk_pipeline: MKW_PIPE_AUTOSAVE_S='%s' is not a number of seconds: default 20", e);
            s = 20;
        }
        ivl = (int64_t)s * 1000;
        if (ivl != 20000) rt_log("vk_pipeline: autosave %s (MKW_PIPE_AUTOSAVE_S)", ivl > 0 ? e : "off while running");
    }
    // Not in a race (#533, perf-deck: 0.3-1.1 s hitches mid-race on the Deck): the copy holds the driver's cache lock,
    // which the replay's fast links wait on. The keys above still go every 2 s; the cache follows at the next menu.
    if (ivl <= 0 || race_scene_on()) return;
    if (!compacted && incremental) {
        compacted = 1;
        if (new_loaded > (1u << 20) && new_loaded > base_loaded / COMPACT_DIVISOR) compact();
    }
    plat_mutex_lock(&idx_lock);
    int delta_dirty = ids_n != ids_saved || dirty[1] != dirty_saved[1];
    int base_dirty = dirty[0] != dirty_saved[0] || dirty[2] != dirty_saved[2];
    plat_mutex_unlock(&idx_lock);
    if (!incremental) {
        if (!delta_dirty && !base_dirty) return;
        if (now - last_ms < autosave_wait_ms(base_written, (uint64_t)ivl)) return;
        last_ms = now;
        cache_save_ex(1, 1);
        return;
    }
    int do_delta = delta_dirty && now - last_ms >= autosave_wait_ms(new_written, (uint64_t)ivl);
    int do_base = base_dirty && (!last_base_ms || now - last_base_ms >= autosave_wait_ms(base_written, (uint64_t)ivl));
    if (!do_delta && !do_base) return;
    if (do_delta) last_ms = now;
    if (do_base) last_base_ms = now;
    cache_save_ex(do_delta, do_base);
}

// On its own thread: the save (vkGetPipelineCacheData and the file write, about 60 ms) and the key appends (a flush to
// the disk each) ran on the present thread, and the render thread waited for it to take the next frame.
static void autosave_main(void *arg) {
    plat_thread_background();   // off the frame's fast cores (MKW_FAST_CORES)
    (void)arg;
    plat_thread_priority(PLAT_PRIO_BELOW_NORMAL);
    for (;;) {
        plat_sleep_ms(500);
        autosave_once();
    }
}

void vk_pipeline_autosave(void) {
    static int32_t started;
    if (!P.ready || plat_xchg32(&started, 1)) return;
    if (!plat_thread_spawn(autosave_main, NULL, "pipe autosave", 0))
        rt_log("vk_pipeline: cannot start the autosave thread; the cache is saved at exit only");
}

// vk_pipeline_shutdown, after the pipelines: not while the autosave thread copies a cache.
void cache_destroy(void) {
    plat_mutex_lock(&save_lock);
    VkPipelineCache *all[3] = {&P.cache, &P.delta, &P.delta_old};
    for (int i = 0; i < 3; i++) {
        if (*all[i]) vkDestroyPipelineCache(P.device, *all[i], NULL);
        *all[i] = VK_NULL_HANDLE;
    }
    plat_mutex_unlock(&save_lock);
}
