"""The present path's decisions in runtime/gfx/nvn/host/gfx_present.c, cut from the real source and built without a
window or a GPU:

- gfx_fit_rect: the picture keeps its aspect ratio in the part of a larger surface the window shows, centred, with
  even bars (#140), or fills it with MKW_PICTURE_FIT=stretch.
- vk_present_flip_time: a flip's call goes half a refresh before the first vblank it can make, on the vblank clock
  learned from the present waits; none before 8 of them, nor in immediate mode, which has no vblanks (#886) unless
  MKW_IMMEDIATE_AT_TIME=0.
- pick_present_mode: mailbox becomes FIFO with frame generation (MKW_FG_MAILBOX=1 keeps it), and relaxed FIFO stands
  in for a mailbox the surface lacks; whatever is missing falls back to FIFO.
- gfx_window_focus_hold / gfx_window_pause: a plugin's hold and the pause key add up.
- window_end: the log is on the disk after the last step that logs and before the process ends, restarts or goes back
  to the start screen; a GPU reset at that end that took the machine down left mkw.log empty (#1205).
- the swapchain's format is picked from the surface's whole list: NVIDIA's runs past 64 entries with HDR10's last
  (#1240), and a cut at 64 left the display in SDR.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_present.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_present.c"

HARNESS = r"""
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static int ab_side;
static int rt_ab(void) { return ab_side; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static const char *env(const char *k) { return getenv(k); }
static int rt_knob(const char *k, const char *d) {
    char name[64];
    snprintf(name, sizeof name, "MKW_%s", k);
    const char *v = env(name);
    v = v ? v : d;
    return !strcmp(v, "ab") ? 2 : atoi(v);
}
static const char *cfg_get(const char *k) { return env(k); }
static const char *cfg_value(const char *k) {
    const char *v = env(k);
    return v ? v : !strcmp(k, "MKW_VK_PRESENT") ? "fifo" : "fit";
}

typedef enum {
    VK_PRESENT_MODE_IMMEDIATE_KHR = 0, VK_PRESENT_MODE_MAILBOX_KHR = 1, VK_PRESENT_MODE_FIFO_KHR = 2,
    VK_PRESENT_MODE_FIFO_RELAXED_KHR = 3,
} VkPresentModeKHR;
typedef void *VkPhysicalDevice;
static void *g_surface;
static VkPresentModeKHR offered[8];
static uint32_t n_offered;
static void vkGetPhysicalDeviceSurfacePresentModesKHR(VkPhysicalDevice pd, void *s, uint32_t *n, VkPresentModeKHR *m) {
    (void)pd, (void)s;
    if (m) memcpy(m, offered, sizeof *m * (*n < n_offered ? *n : n_offered));
    *n = n_offered;
}
static int vk_fg_wanted(void) { return env("TEST_FG") != NULL; }

static double refresh_hz = 60;
static double vk_present_refresh_hz(void) { return refresh_hz; }
static struct { PlatMutex m; uint64_t vb; int vb_n; } PW;   // the vblank clock pw_main keeps
static int hold_out, hold_suspend;
static int oe_hold_focus(int out, int suspend) { hold_out = out, hold_suspend = suspend; return 1; }
static void step(const char *s) { printf("%s\n", s); }
static void plugins_exit(void) { step("plugins_exit"); }
static void fs_save_flush(void) { step("fs_save_flush"); }
static void vk_pipeline_prewarm_abandon(void) { step("vk_pipeline_prewarm_abandon"); }
static void vk_pipeline_save(void) { step("vk_pipeline_save"); }
static void prof_write(void) { step("prof_write"); }
static void rt_log_sync(void) { step("rt_log_sync"); }
static void rt_back_to_start(void) { step("rt_back_to_start"); exit(0); }
static void rt_restart_game(void) { step("rt_restart_game"); exit(0); }
static _Noreturn void plat_exit(int code) { step("plat_exit"); exit(code); }

#include "fit.inc"
#include "mode.inc"
#include "clock.inc"
#include "hold.inc"
#include "end.inc"

static void fit(int cw, int ch, int dw, int dh) {
    int r[4];
    gfx_fit_rect(cw, ch, dw, dh, r);
    printf("%d %d %d %d\n", r[0], r[1], r[2], r[3]);
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "fit")) {
        fit(1920, 1080, 1280, 800);    // Steam Deck: bars above and below
        fit(1920, 1080, 2560, 1080);   // ultrawide: bars at the sides
        fit(1920, 1080, 1920, 1080);
        fit(1920, 1080, 1001, 1000);
        fit(0, 0, 640, 480);
    } else if (!strcmp(argv[1], "canvas")) {   // the 16:9 canvas of a picture placed at to
        int cases[][6] = {{1920, 1080, 0, 40, 1280, 720}, {2520, 1080, 0, 0, 2560, 1097},
                          {3840, 1080, 0, 0, 3840, 1080}, {1280, 960, 0, 0, 1280, 960}, {0, 0, 1, 2, 3, 4}};
        for (int i = 0; i < 5; i++) {
            int r[4];
            gfx_canvas_rect(cases[i][0], cases[i][1], &cases[i][2], r);
            printf("%d %d %d %d\n", r[0], r[1], r[2], r[3]);
        }
    }
    if (!strcmp(argv[1], "mode")) {   // the offered modes in argv[2...]
        for (int i = 2; i < argc; i++) offered[n_offered++] = (VkPresentModeKHR)atoi(argv[i]);
        VkPresentModeKHR m = pick_present_mode(NULL);
        printf("%d %s\n", (int)m, gfx_window_present_mode());
    }
    if (!strcmp(argv[1], "flip")) {   // learned vblanks, then the flip time for t
        const char *mode = argv[2];
        __atomic_store_n(&g_present_got, mode, __ATOMIC_RELEASE);
        PW.vb = 1000000000ull, PW.vb_n = atoi(argv[3]);
        printf("%llu\n", (unsigned long long)vk_present_flip_time(strtoull(argv[4], 0, 10)));
    }
    if (!strcmp(argv[1], "end")) {   // how the window closed: 0 exit, 1 to the start screen, 2 restart
        int how = atoi(argv[2]);
        if (how == 1) gfx_window_closed_to_start();
        if (how == 2) gfx_window_closed_restart();
        gfx_window_closed();
    }
    if (!strcmp(argv[1], "hold")) {
        gfx_window_focus_hold(1, 0);
        assert(hold_out == 1 && hold_suspend == 0);
        gfx_window_pause(1);
        assert(hold_out == 1 && hold_suspend == 1 && gfx_window_focus_held());
        gfx_window_focus_hold(0, 0);
        assert(hold_out == 1 && hold_suspend == 1 && gfx_window_paused());   // the pause stays
        gfx_window_pause(0);
        assert(hold_out == 0 && hold_suspend == 0 && !gfx_window_focus_held());
        gfx_window_focus_hold(1, 1);
        assert(hold_out == 1 && hold_suspend == 1);
        puts("ok");
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "fit.inc": srccut.function(SOURCE, "void gfx_fit_rect(") + srccut.function(SOURCE, "void gfx_canvas_rect("),
        "mode.inc": srccut.between(SOURCE, "static const char *g_present_got", "void gfx_swapchain_lock("),
        "clock.inc": srccut.function(SOURCE, "static int clock_has_vblanks(")
        + srccut.function(SOURCE, "uint64_t vk_present_flip_time("),
        "hold.inc": srccut.between(SOURCE, "static volatile int32_t g_focus_hold", "// The window was closed:"),
        "end.inc": srccut.between(SOURCE, "enum { END_EXIT", "// MKW_FULLSCREEN=1"),
    }
    return srccut.build(tmp_path_factory.mktemp("gfx_present"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


def run(exe: Path, *args: str, **env: str) -> list[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "TEST_"))}
    r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=30, env={**clean, **env})
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_fit_rect(exe: Path) -> None:
    assert run(exe, "fit") == ["0 40 1280 720", "320 0 1920 1080", "0 0 1920 1080", "0 218 1001 564", "0 0 640 480"]
    assert run(exe, "fit", MKW_PICTURE_FIT="stretch")[0] == "0 0 1280 800"


def test_canvas_rect(exe: Path) -> None:
    """The touch panel's 16:9 canvas: the whole of a 16:9 picture, the middle of a 21:9 or 32:9 one (host_ui_proj fits
    the 2D there), the middle band of a 4:3 one."""
    assert run(exe, "canvas") == ["0 40 1280 720", "305 0 1950 1097", "960 0 1920 1080", "0 120 1280 720", "1 2 3 4"]


IMM, MAIL, FIFO, RELAXED = "0", "1", "2", "3"


@pytest.mark.parametrize(("env", "offered", "expected"), [
    ({}, [IMM, MAIL, FIFO], "2 fifo"),
    ({"MKW_VK_PRESENT": "mailbox"}, [IMM, MAIL, FIFO], "1 mailbox"),
    ({"MKW_VK_PRESENT": "mailbox", "TEST_FG": "1"}, [IMM, MAIL, FIFO], "2 fifo"),        # frame generation
    ({"MKW_VK_PRESENT": "mailbox", "TEST_FG": "1", "MKW_FG_MAILBOX": "1"}, [MAIL, FIFO], "1 mailbox"),
    ({"MKW_VK_PRESENT": "mailbox"}, [FIFO, RELAXED], "3 fifo"),                         # AMD without mailbox
    ({"MKW_VK_PRESENT": "immediate"}, [IMM, FIFO], "0 immediate"),
    ({"MKW_VK_PRESENT": "immediate"}, [FIFO, RELAXED], "2 fifo"),
])  # fmt: skip
def test_present_mode(exe: Path, env: dict[str, str], offered: list[str], expected: str) -> None:
    assert run(exe, "mode", *offered, **env) == [expected]


def test_flip_time_on_the_vblank_clock(exe: Path) -> None:
    # vblanks every 16.667 ms from t = 1 s: a flip wanted at 1.010 s goes in for the vblank at 1.0333 s, called half a
    # refresh before it (1.025 s); one wanted at 1.000 s is too close to 1.0167 s's half refresh and takes it anyway
    assert run(exe, "flip", "fifo", "8", "1010000000") == ["1025000000"]
    assert run(exe, "flip", "fifo", "8", "1000000000") == ["1008333333"]
    assert run(exe, "flip", "fifo", "7", "1010000000") == ["0"]  # fewer than 8 present waits: no clock yet
    assert run(exe, "flip", "immediate", "8", "1010000000") == ["0"]  # no vblanks in immediate (#886)
    assert run(exe, "flip", "immediate", "8", "1010000000", MKW_IMMEDIATE_AT_TIME="0") == ["1025000000"]


def test_focus_holds_add_up(exe: Path) -> None:
    assert run(exe, "hold") == ["ok"]


@pytest.mark.parametrize(("how", "last"), [("0", "plat_exit"), ("1", "rt_back_to_start"), ("2", "rt_restart_game")])
def test_log_on_disk_before_the_end(exe: Path, how: str, last: str) -> None:
    steps = [
        "plugins_exit",
        "fs_save_flush",
        "vk_pipeline_prewarm_abandon",
        "vk_pipeline_save",
        "prof_write",
        "rt_log_sync",
        last,
    ]
    assert run(exe, "end", how) == steps


FORMATS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int VkResult;
typedef struct { int format, colorSpace; } VkSurfaceFormatKHR;
enum { VK_FORMAT_B8G8R8A8_UNORM = 44, VK_FORMAT_R8G8B8A8_UNORM = 37, VK_FORMAT_A2B10G10R10_UNORM_PACK32 = 64,
       VK_COLOR_SPACE_SRGB_NONLINEAR_KHR = 0, VK_COLOR_SPACE_HDR10_ST2084_EXT = 1000104008 };
typedef struct { void *phys; } VkCtx;
static VkCtx ctx;
static void *g_surface;
static uint32_t offered;   // the driver's list: sRGB pairs first, HDR10's last, as NVIDIA's
static VkResult vkGetPhysicalDeviceSurfaceFormatsKHR(void *p, void *s, uint32_t *n, VkSurfaceFormatKHR *f) {
    (void)p, (void)s;
    if (!f) { *n = offered; return 0; }
    uint32_t k = *n < offered ? *n : offered;
    for (uint32_t i = 0; i < k; i++)
        f[i] = i + 1 == offered ? (VkSurfaceFormatKHR){VK_FORMAT_A2B10G10R10_UNORM_PACK32, VK_COLOR_SPACE_HDR10_ST2084_EXT}
                                : (VkSurfaceFormatKHR){VK_FORMAT_B8G8R8A8_UNORM, VK_COLOR_SPACE_SRGB_NONLINEAR_KHR};
    *n = k;
    return 0;
}
static int gfx_hdr_pick(const VkSurfaceFormatKHR *f, uint32_t n, VkSurfaceFormatKHR *out) {
    for (uint32_t i = 0; i < n; i++)
        if (f[i].colorSpace == VK_COLOR_SPACE_HDR10_ST2084_EXT) { *out = f[i]; return 1; }
    return 0;
}
static int pick(void) {
    VkCtx *c = &ctx;
#include "formats.inc"
    return sf.colorSpace == VK_COLOR_SPACE_HDR10_ST2084_EXT;
}
int main(int argc, char **argv) {
    (void)argc;
    offered = (uint32_t)atoi(argv[1]);
    printf("%d\n", pick());
    return 0;
}
"""


@pytest.mark.parametrize("offered", [8, 64, 120])
def test_the_whole_surface_format_list_is_read(tmp_path: Path, offered: int) -> None:
    # #1240: NVIDIA's Wayland list runs past 64 with the colour-space extension and HDR10 comes last; cut at 64, it
    # was never seen
    cut = srccut.between(SOURCE, "    uint32_t nf = 0;", "    // one image past the minimum")
    r = srccut.run(srccut.build(tmp_path, FORMATS, {"formats.inc": cut}), str(offered))
    assert r.returncode == 0 and r.stdout.strip() == "1", r.stdout + r.stderr
