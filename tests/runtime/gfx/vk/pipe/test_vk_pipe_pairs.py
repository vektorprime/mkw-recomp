"""The boot's prewarm of compute pipelines and shader libraries in runtime/gfx/vk/pipe/vk_pipe_pairs.c, cut from the
real source with the shaders, the driver, the threads and the clock scripted:

- a stall (no job finished for the limit) puts every compute job not back from the driver in the stuck list, the ones
  inside it and the ones still queued, not a thread's worth (#1084, #1067); jobs stuck before are not queued again on
  that driver (#1051, #1031). Compute programs with 8 control barriers or more go last, so what the driver does not
  finish is the queue's end.
- without a stall each job is built once, the heavy ones last; a record naming a missing shader is dropped.
- below max(2 GiB, 1/8 of RAM) free the workers stop building libraries and drop them for the draws (#733); after a
  stall they drop the rest of the queue without building it.
- pipeline-pairs.bin is read beside pipeline-keys.bin (also after a backslash), and one of another version or length
  is ignored.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_pairs.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_pairs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// platform: no locks, fake threads (none run: in the driver for ever) unless inline_workers, a clock of 1 s a call
typedef int PlatMutex;
typedef struct PlatThread PlatThread;
typedef void (*PlatThreadFn)(void *);
enum { PLAT_PRIO_IDLE, PLAT_PRIO_NORMAL };
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static int64_t plat_inc64(volatile int64_t *p) { return ++*p; }
static void plat_thread_background(void) {}
static void plat_thread_priority(int p) { (void)p; }
static void plat_sleep_ms(unsigned ms) { (void)ms; }
static int inline_workers;
static PlatThread *plat_thread_new(PlatThreadFn fn, void *arg, const char *name) {
    (void)fn, (void)arg, (void)name;
    return inline_workers ? NULL : (PlatThread *)&inline_workers;
}
static int plat_thread_join_ns(PlatThread *t, uint64_t ns) { (void)t, (void)ns; return 0; }
static void plat_thread_set_priority(PlatThread *t, int p) { (void)t, (void)p; }
static void plat_thread_detach(PlatThread *t) { (void)t; }
static uint32_t plat_cpu_count(void) { return 2; }
static uint64_t clock_s;
static uint64_t plat_now_ns(void) { return clock_s++ * 1000000000ull; }
static void plat_exit(int c) { exit(c); }
static float ram_used, ram_total = -1;
static void plat_mem_info(float *used, float *total, float *proc) { *used = ram_used, *total = ram_total, *proc = 0; }
static uint8_t *pairs_file;
static uint64_t pairs_len;
static char read_path[300];
static uint8_t *plat_file_read(const char *path, uint64_t *len) {
    snprintf(read_path, sizeof read_path, "%s", path);
    if (!pairs_file) return NULL;
    uint8_t *b = malloc(pairs_len);
    memcpy(b, pairs_file, pairs_len);
    *len = pairs_len;
    return b;
}
static const char *cfg_get(const char *k) { return getenv(k); }
static void rt_log(const char *f, ...) { (void)f; }

// shaders: each named by the first byte of its key
enum { GFX_STAGE_VS, GFX_STAGE_FS, GFX_STAGE_CS };
enum { GFX_MESH_NONE };
enum { GFX_TYPE_FLOAT, GFX_TYPE_UINT, GFX_TYPE_SINT };
typedef struct GfxShader { int stage, first_store; uint8_t key[32]; const uint32_t *spv; uint64_t n; } GfxShader;
typedef struct { int unused; } GfxShaderIo;
typedef struct { int attr_type[16], out_type[8]; } GfxShaderAnswers;
static GfxShader shaders[8];
static int nshaders;
static void gfx_shader_prewarm(const uint8_t (*ids)[32], size_t n, const GfxShader **out) {
    for (size_t i = 0; i < n; i++)
        for (int k = 0; k < nshaders; k++)
            if (!memcmp(ids[i], shaders[k].key, 32)) out[i] = &shaders[k];
}
static const uint32_t *gfx_shader_spirv(const GfxShader *s, uint64_t *n) { *n = s->n; return s->spv; }
static void gfx_shader_spirv_quiet(int on) { (void)on; }
static uint64_t gfx_shader_spirv_release(void) { return 0; }
static int gfx_shader_stage(const GfxShader *s) { return s->stage; }
static int gfx_shader_first_store(const GfxShader *s, int ind) { (void)ind; return s->first_store; }
static const uint8_t *gfx_shader_key(const GfxShader *s) { return s->key; }
static const GfxShader *gfx_shader_cs_variant(const GfxShader *s) { (void)s; return NULL; }
static uint32_t gfx_shader_inputs(const GfxShader *s, GfxShaderIo *io) { (void)s, (void)io; return 0; }
static uint32_t gfx_shader_int_inputs(const GfxShader *s) { (void)s; return 0; }
static uint32_t gfx_shader_raw_outputs(const GfxShader *s) { (void)s; return 0; }
static const GfxShader *gfx_shader_int_variant(const GfxShader *s, const GfxShaderAnswers *a) { (void)a; return s; }
static int gfx_shader_mesh_kind(const GfxShader *s) { (void)s; return GFX_MESH_NONE; }
static const GfxShader *gfx_shader_mesh_cs_vs(void) { return NULL; }
static int vk_mesh_cs_on(void) { return 0; }

// the pipeline cache: graphics libraries off (no pipeline library), their entry points never reached
typedef void *VkPipeline;
enum { VK_COMPARE_OP_GREATER = 4, VK_COMPARE_OP_GREATER_OR_EQUAL = 6 };
enum { NVN_DRAW_PRIMITIVE_TRIANGLES = 4, NVN_POLYGON_MODE_FILL = 2 };
enum { LIB_VI, LIB_PR, LIB_FS, LIB_FO };
typedef struct { int building; void *job; int id; } Lib;
typedef struct { int unused; } Layout, Bindings, ViKey, PrKey, FoKey;
typedef struct { const GfxShader *vs, *fs; int samples, prim, depth_minus_w; struct { int mode; } poly; } VkPipeState;
typedef struct { const GfxShader *fs; uint8_t samples, indep, alpha_func, dsb, a2c; } GKey;
typedef struct { int kind; const GfxShader *fs; uint8_t dsb, samples, a2c, alpha_func; } FsKey;
static struct { PlatMutex lock; int gpl, indep, ready; } P;
static struct { char path[256]; } K;
static void vs_outs(const GfxShader *v, const GfxShader *f, GfxShaderIo *io) { (void)v, (void)f, (void)io; abort(); }
static int add_stage(Bindings *b, const GfxShader *s, int x) { (void)b, (void)s, (void)x; abort(); }
static Layout *layout_pair(Bindings *b, Bindings *f) { (void)b, (void)f; abort(); }
static void gkey_fill(const VkPipeState *s, GKey *k) { (void)s, (void)k; abort(); }
static void lib_keys(const VkPipeState *s, const GKey *k, ViKey *v, PrKey *p, FsKey *f, FoKey *o) {
    (void)s, (void)k, (void)v, (void)p, (void)f, (void)o;
    abort();
}
static uint64_t key_hash(const void *k, size_t n) { (void)k, (void)n; return 0; }
static Lib *lib_find(uint64_t h, const void *k, uint32_t n) { (void)h, (void)k, (void)n; return NULL; }
static Lib *lib_new(uint64_t h, const void *k, uint32_t n) { (void)h, (void)k, (void)n; return NULL; }
static VkPipeline lib_build(Lib *b, int kind, const VkPipeState *s, const GKey *k, Layout *l) {
    (void)kind, (void)s, (void)k, (void)l;
    printf("build %d\n", b->id);
    b->building = 0;
    return NULL;
}
static void lib_drop(Lib *b) { printf("drop %d\n", b->id); }
typedef enum { VK_PREWARM_IDLE = 0, VK_PREWARM_LOADING, VK_PREWARM_PAIRS, VK_PREWARM_KEYS } VkPrewarmPhase;
static void prewarm_progress_set(VkPrewarmPhase ph, uint32_t done, uint32_t total) { (void)ph, (void)done, (void)total; }
static void prewarm_progress_inc(VkPrewarmPhase ph) { (void)ph; }
static int vk_pipeline_compute_warm(const GfxShader *cs, uint32_t first) {
    printf("warm %c %u\n", cs->key[0], first);
    return 1;
}
static const char *stuck_before = "";   // "S0": shader S's split 0 stuck on an earlier start
static void stuck_load(const char *path) { (void)path; }
static int stuck_has(const uint8_t key[32], uint32_t first) {
    for (const char *p = stuck_before; p[0] && p[1]; p += 2)
        if (p[0] == key[0] && (uint32_t)(p[1] - '0') == first) return 1;
    return 0;
}
static void stuck_add(const uint8_t key[32], uint32_t first) { printf("stuck %c %u\n", key[0], first); }
static void stuck_write(void) {}
static void vk_pipeline_async_enable(void) {}
static void vk_pipeline_prewarm(void) {}
static void vk_pipeline_save(void) {}
static void vk_pipeline_shutdown(void) {}

#include "pairs.inc"

static uint32_t heavy_spv[5 + 3 * 8], light_spv[5 + 3 * 2];
static GfxShader *shader(char name, int stage, int first_store, const uint32_t *spv, uint64_t n) {
    GfxShader *s = &shaders[nshaders++];
    s->key[0] = (uint8_t)name, s->stage = stage, s->first_store = first_store, s->spv = spv, s->n = n;
    return s;
}
static void write_pairs(const char *names, uint32_t version, int extra) {   // compute records of these shaders
    size_t n = strlen(names), len = sizeof(PairsHeader) + n * sizeof(PairRec) + (size_t)extra;
    pairs_file = calloc(1, len), pairs_len = len;
    PairsHeader h = {{'M', 'K', 'W', '_', 'P', 'A', 'I', 'R'}, version, (uint32_t)n};
    memcpy(pairs_file, &h, sizeof h);
    for (size_t i = 0; i < n; i++) {
        PairRec r = {{0}, {0}, PAIR_CS};
        r.vs[0] = (uint8_t)names[i];
        memcpy(pairs_file + sizeof h + i * sizeof r, &r, sizeof r);
    }
}
static void barriers(uint32_t *w, int n, int bars) {   // n 3-word instructions, the first bars of them barriers
    for (int i = 0; i < n; i++) w[5 + 3 * i] = 3u << 16 | (i < bars ? 224u : 62u);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    snprintf(K.path, sizeof K.path, "C:\\mkw\\cache\\pipeline-keys.bin");
    barriers(heavy_spv, 8, 8), barriers(light_spv, 2, 1);
    shader('H', GFX_STAGE_CS, 1, heavy_spv, 5 + 3 * 8);   // heavy, with two first-store splits
    shader('L', GFX_STAGE_CS, 0, light_spv, 5 + 3 * 2);
    shader('S', GFX_STAGE_CS, 0, light_spv, 5 + 3 * 2);
    shader('V', GFX_STAGE_VS, 0, light_spv, 5 + 3 * 2);   // a vertex shader in a compute record: dropped
    if (!strcmp(s, "barriers")) printf("%u %u\n", cs_barriers(&shaders[0]), cs_barriers(&shaders[1]));
    if (!strcmp(s, "stall") || !strcmp(s, "finish")) {
        stuck_before = "S0";
        inline_workers = !strcmp(s, "finish");
        write_pairs("HLSVX", PAIRS_VERSION, 0);
        pairs_prewarm();
        printf("queued");
        for (size_t i = 0; i < PJ.n && PJ.stalled; i++) printf(" %c%u", PJ.j[i].cs->key[0], PJ.j[i].first);
        printf(" n %zu stalled %d finished %d\n", PJ.n, PJ.stalled, PJ.finished);
    }
    if (!strcmp(s, "path")) {
        pairs_prewarm();
        printf("%s\n", read_path);
    }
    if (!strcmp(s, "version") || !strcmp(s, "length")) {
        write_pairs("L", !strcmp(s, "version") ? PAIRS_VERSION + 1 : PAIRS_VERSION, !strcmp(s, "length") ? 4 : 0);
        size_t n = 0;
        char path[300];
        PairRec *r = pairs_read(&n, path, sizeof path);
        printf("%s %zu\n", r ? "read" : "none", n);
    }
    if (!strcmp(s, "ram")) {   // used and total MB in argv[2], argv[3]
        ram_used = (float)atof(argv[2]), ram_total = (float)atof(argv[3]);
        printf("%d\n", pairs_low_ram());
    }
    if (!strcmp(s, "worker-low") || !strcmp(s, "worker-stalled")) {   // 3 fragment libraries and one compute job
        static Lib libs[3] = {{1, NULL, 0}, {1, NULL, 1}, {1, NULL, 2}};
        static PairJob jobs[4];
        for (int i = 0; i < 3; i++) jobs[i] = (PairJob){.kind = LIB_FS, .b = &libs[i]};
        jobs[3] = (PairJob){.kind = JOB_CS, .cs = &shaders[1]};
        PJ.j = jobs, PJ.n = 4;
        ram_used = 15000, ram_total = 16384;   // 1.4 GB free of 16: under 2 GiB
        if (!strcmp(s, "worker-stalled")) PJ.stalled = 1, ram_total = -1;
        pairs_worker(NULL);
        printf("done %lld\n", (long long)PJ.done);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "vk_pipe_internal.h"', 1)[1]
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_pipe_pairs"), HARNESS, {"pairs.inc": body}, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_heavy_compute_programs_by_their_barriers(exe: Path) -> None:
    assert out(exe, "barriers") == ["8 1"]


def test_a_stall_puts_every_compute_job_not_back_in_the_stuck_list(exe: Path) -> None:
    # #1084: the light L first, the heavy H's three splits last; none came back, so all four are stuck, the queued
    # ones too. S was stuck before and is not queued (#1051); V (a vertex shader) and X (missing) are dropped
    assert out(exe, "stall") == [
        "stuck L 0",
        "stuck H 0",
        "stuck H 1",
        "stuck H 2",
        "queued L0 H0 H1 H2 n 4 stalled 1 finished 0",
    ]


def test_without_a_stall_each_job_is_built_once_heavy_last(exe: Path) -> None:
    assert out(exe, "finish") == ["warm L 0", "warm H 0", "warm H 1", "warm H 2", "queued n 4 stalled 0 finished 1"]


def test_the_pairs_file_is_read_beside_the_keys_file(exe: Path) -> None:
    assert out(exe, "path") == ["C:\\mkw\\cache\\pipeline-pairs.bin"]


@pytest.mark.parametrize("case", ["version", "length"])
def test_a_pairs_file_of_another_version_or_length_is_ignored(exe: Path, case: str) -> None:
    assert out(exe, case) == ["none 0"]


@pytest.mark.parametrize(
    ("used", "total", "low"),
    [("14000", "16384", 0), ("14500", "16384", 1), ("28000", "32768", 0), ("29000", "32768", 1), ("1", "-1", 0)],
)
def test_low_ram_is_under_2_gib_or_an_eighth_free(exe: Path, used: str, total: str, low: int) -> None:
    # #733: 16 GB needs 2 GiB free, 32 GB needs 4 GiB; no reading (total -1) is never low
    assert out(exe, "ram", used, total) == [str(low)]


def test_with_low_ram_the_workers_drop_the_libraries_for_the_draws(exe: Path) -> None:
    assert out(exe, "worker-low") == ["drop 0", "drop 1", "drop 2", "warm L 0", "done 4"]


def test_after_a_stall_the_workers_drop_the_rest_unbuilt(exe: Path) -> None:
    assert out(exe, "worker-stalled") == ["drop 0", "drop 1", "drop 2", "done 4"]
