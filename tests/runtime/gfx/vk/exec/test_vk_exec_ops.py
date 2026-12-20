"""Compute dispatch and push-constant pieces of runtime/gfx/vk/exec/vk_exec_ops.c, cut from the real source with the
command buffer and the texture cache scripted (each command printed):

- dispatch_first_store: a program whose first invocation alone resets a counter the other workgroups append to runs
  that reset as a 1x1x1 dispatch of its own first, then a barrier, then the rest (#524); for an indirect dispatch too
  (#1065: the scenery lists of indirect dispatches). Not for a grid the split does not cover (form 1 with y > 1, or
  z > 1), with MKW_FIRST_STORE=0, or without both pipelines.
- mark_compute_writes: a dispatch's storage-image stores mark each written texture for the write-back, so the CPU
  reads the water's collision height map (#410); sampled images, bindings the shader does not write and empty slots
  are not marked.
- OP_PUSH_CONST: a graphics push reaches every graphics stage's c24 (MKW's SMAA metrics, pushed with stage 0 and read
  in a fragment shader: 08e36262), a compute push only the compute stage's; out of the bank's 256 bytes nothing.
- OP_BIND_TEX / OP_BIND_IMG: redundant binds leave tex_serial and fs_tex_serial unchanged; VS texture and image binds
  bump only tex_serial; FS texture binds bump both tex_serial and fs_tex_serial.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_ops.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_ops.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NVN_BIND_STAGES 8
#define NVN_STAGE_CS 5
enum { NVN_C24_BYTES = 256 };
#define RT_KNOB_ON(mode) ((mode) == 2 ? 0 : (mode) == 3 ? 1 : (mode))
static int rt_knob(const char *name, const char *def) {
    char k[64];
    snprintf(k, sizeof k, "MKW_%s", name);
    const char *v = getenv(k);
    return atoi(v ? v : def);
}
static void rt_log(const char *f, ...) { (void)f; }

typedef void *VkPipeline, *VkCommandBuffer;
enum { VK_PIPELINE_BIND_POINT_COMPUTE = 1 };
enum { GFX_RES_TEX, GFX_RES_IMG };
enum { VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE = 2, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE = 3 };
typedef struct { int32_t slot; uint32_t flags; } GfxRes;
typedef struct { int kind, type; uint32_t count; const GfxRes *res; } VkPipeBinding;
typedef struct { uint32_t n_bindings; const VkPipeBinding *bindings; } VkPipeInfo;
typedef struct { uint64_t img[NVN_BIND_STAGES][32]; uint8_t c24[2][NVN_C24_BYTES]; VkCommandBuffer cb;
                 uint64_t recorded; } VkExec;
typedef struct { int32_t x, y, z; uint64_t caller; } p_dispatch;
typedef struct { int32_t stage, offset, size, pad_; uint8_t data[]; } p_push_const;
typedef struct GfxShader { int form_direct, form_indirect; uint8_t key[32]; } GfxShader;
enum { OP_PUSH_CONST = 1 };

static int pipelines = 1;
static int gfx_shader_first_store(const GfxShader *s, int indirect) { return indirect ? s->form_indirect : s->form_direct; }
static const uint8_t *gfx_shader_key(const GfxShader *s) { return s->key; }
static VkPipeline vk_pipeline_compute_first(const GfxShader *cs, int part, void *info) {
    (void)cs, (void)info;
    return pipelines ? (VkPipeline)(uintptr_t)part : NULL;
}
static void bind_pipeline(VkExec *ex, int point, VkPipeline p) { (void)ex, (void)point; printf("bind %d\n", (int)(uintptr_t)p); }
static void vkCmdDispatch(VkCommandBuffer cb, uint32_t x, uint32_t y, uint32_t z) { (void)cb; printf("dispatch %ux%ux%u\n", x, y, z); }
static void vk_exec_barrier(VkExec *ex) { (void)ex; printf("barrier\n"); }
static void vk_texture_compute_written(int id) { printf("written %#x\n", id); }

#include "ops.inc"

static int push_case(VkExec *ex, uint32_t op, const void *payload) {   // the case through bind_state's end
    switch (op) {
#include "push.inc"

static VkExec ex;
int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "first")) {   // argv: direct form, indirect form, x y z or "ind", pipelines
        GfxShader cs = {atoi(argv[2]), atoi(argv[3]), {0}};
        pipelines = argc > 5 ? atoi(argv[5]) : 1;
        p_dispatch d = {0, 0, 0, 0};
        if (strcmp(argv[4], "ind")) sscanf(argv[4], "%dx%dx%d", &d.x, &d.y, &d.z);
        dispatch_first_store(&ex, &cs, strcmp(argv[4], "ind") ? &d : NULL);
        printf("end\n");
    }
    if (!strcmp(s, "writes")) {
        static const GfxRes written = {2, 4 | 1}, read_only = {4, 1}, sampled = {6, 4};
        const VkPipeBinding b[] = {
            {GFX_RES_IMG, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 3, &written},     // slots 2, 3, 4: 3 is empty
            {GFX_RES_IMG, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, &read_only},   // not written by the shader
            {GFX_RES_TEX, VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, 1, &sampled},
            {GFX_RES_IMG, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 0, NULL},
        };
        VkPipeInfo info = {4, b};
        ex.img[NVN_STAGE_CS][2] = 0x700012345ull, ex.img[NVN_STAGE_CS][4] = 0x6789a;
        ex.img[NVN_STAGE_CS][6] = 0x11111, ex.img[0][2] = 0x22222;
        mark_compute_writes(&ex, &info);
    }
    if (!strcmp(s, "push")) {   // argv: stage offset size
        uint8_t raw[sizeof(p_push_const) + 256];
        p_push_const *b = (p_push_const *)(void *)raw;
        b->stage = atoi(argv[2]), b->offset = atoi(argv[3]), b->size = atoi(argv[4]);
        memset(b->data, 0xab, 256);
        printf("%d", push_case(&ex, OP_PUSH_CONST, b));
        for (int st = 0; st < NVN_BIND_STAGES; st++) printf(" %d", ex.c24[st == NVN_STAGE_CS][b->offset < 256 ? b->offset : 0] == 0xab);
        printf("\n");
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "ops.inc": srccut.function(SOURCE, "static void mark_compute_writes(")
        + srccut.function(SOURCE, "static void dispatch_first_store("),
        "push.inc": srccut.between(SOURCE, "    case OP_PUSH_CONST: {", "void vk_exec_op_draw("),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_ops"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str, **env: str) -> list[str]:
    old = {k: os.environ.pop(k, None) for k in ("MKW_FIRST_STORE", *env)}
    os.environ.update(env)
    try:
        r = srccut.run(exe, *args)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


SPLIT = ["bind 1", "dispatch 1x1x1", "barrier", "bind 2", "end"]


@pytest.mark.parametrize(("form", "grid"), [("1", "64x1x1"), ("2", "8x8x1")])
def test_the_first_invocations_reset_runs_first(exe: Path, form: str, grid: str) -> None:
    assert out(exe, "first", form, "0", grid) == SPLIT  # #524


def test_an_indirect_dispatch_splits_too(exe: Path) -> None:
    assert out(exe, "first", "0", "1", "ind") == SPLIT  # #1065


@pytest.mark.parametrize(
    ("form", "grid", "pipes", "env"),
    [
        ("1", "8x8x1", "1", "1"),
        ("2", "8x8x2", "1", "1"),
        ("0", "8x1x1", "1", "1"),
        ("1", "8x1x1", "0", "1"),
        ("1", "8x1x1", "1", "0"),
    ],  # fmt: skip
)
def test_no_split(exe: Path, form: str, grid: str, pipes: str, env: str) -> None:
    # a grid the form does not cover, no first store, a pipeline missing, MKW_FIRST_STORE=0
    assert out(exe, "first", form, "0", grid, pipes, MKW_FIRST_STORE=env) == ["end"]


def test_storage_image_writes_are_marked_for_the_write_back(exe: Path) -> None:
    assert out(exe, "writes") == ["written 0x12345", "written 0x6789a"]  # #410


@pytest.mark.parametrize(
    ("stage", "reached"),
    [("0", "1 1 1 1 1 0 1 1"), ("4", "1 1 1 1 1 0 1 1"), ("5", "0 0 0 0 0 1 0 0")],
)
def test_push_constants_reach_their_stages(exe: Path, stage: str, reached: str) -> None:
    assert out(exe, "push", stage, "16", "16") == [f"1 {reached}"]


@pytest.mark.parametrize(("offset", "size"), [("250", "16"), ("-1", "4"), ("0", "-1")])
def test_a_push_out_of_the_bank_writes_nothing(exe: Path, offset: str, size: str) -> None:
    assert out(exe, "push", "0", offset, size) == ["1 0 0 0 0 0 0 0 0"]


BIND_HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define NVN_BIND_STAGES 8
#define NVN_STAGE_VS 0
#define NVN_STAGE_FS 4
#define W_BIND 0
static void warn_once(int w, const char *f, ...) { (void)w, (void)f; }
typedef struct { int32_t stage, first, n; uint64_t h[32]; } p_bind_handles;
typedef struct {
    uint64_t tex[NVN_BIND_STAGES][128], samp[NVN_BIND_STAGES][128], img[NVN_BIND_STAGES][32];
    uint32_t tex_serial, fs_tex_serial;
} VkExec;
enum { OP_BIND_TEX = 1, OP_BIND_SAMP = 2, OP_BIND_IMG = 3 };

#include "bind_handles.inc"

static void run_op(VkExec *ex, uint32_t op, const void *payload) {
    switch (op) {
#include "bind_cases.inc"
    default: break;
    }
}

int main(void) {
    VkExec ex = {0};
    p_bind_handles b = {.stage = NVN_STAGE_VS, .first = 0, .n = 1, .h = {0x111}};
    run_op(&ex, OP_BIND_TEX, &b);
    assert(ex.tex_serial == 1 && ex.fs_tex_serial == 0);
    // Redundant bind: no serial bump
    run_op(&ex, OP_BIND_TEX, &b);
    assert(ex.tex_serial == 1 && ex.fs_tex_serial == 0);
    // FS texture bind: bumps both tex_serial and fs_tex_serial
    b.stage = NVN_STAGE_FS, b.h[0] = 0x222;
    run_op(&ex, OP_BIND_TEX, &b);
    assert(ex.tex_serial == 2 && ex.fs_tex_serial == 1);
    // Redundant FS bind: no bump
    run_op(&ex, OP_BIND_TEX, &b);
    assert(ex.tex_serial == 2 && ex.fs_tex_serial == 1);
    // Image bind: bumps tex_serial only
    b.h[0] = 0x333;
    run_op(&ex, OP_BIND_IMG, &b);
    assert(ex.tex_serial == 3 && ex.fs_tex_serial == 1);
    // Redundant image bind: no bump
    run_op(&ex, OP_BIND_IMG, &b);
    assert(ex.tex_serial == 3 && ex.fs_tex_serial == 1);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def bind_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "bind_handles.inc": srccut.function(SOURCE, "static int bind_handles("),
        "bind_cases.inc": srccut.between(SOURCE, "    case OP_BIND_TEX: {", "    case OP_PUSH_CONST: {"),
    }
    return srccut.build(
        tmp_path_factory.mktemp("vk_exec_ops_bind"),
        BIND_HARNESS,
        cuts,
        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"),
    )


def test_bind_handles_serial_bumps(bind_exe: Path) -> None:
    r = srccut.run(bind_exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
