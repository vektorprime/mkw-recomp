"""The boot of runtime/core/boot/boot.c, cut from the real source with everything it starts scripted (each call
printed):

- rt_write_png: a PNG of stored deflate blocks that a decoder reads back exactly, also past one 64 KiB block; a
  picture into a folder that does not exist yet makes it; one that cannot be written is logged and the run goes on
  (56e07646: a shot into a deleted folder ended a 2-minute run).
- lock_profile: one game per profile folder (ecdc1abf): a held instance.lock stops the second with a message box and
  its reason; a lock that cannot be opened lets it play as before.
- rt_boot's order: the profile lock first; the race scene after seqwatch, whose slots it reads (ff023bf7); the
  pipeline cache autosave once the prewarm is joined, before the guest starts (#1071); the window opened black before
  the guest's first image (#36, #20); a --shot run without asynchronous pipelines.

Usage: uv run pytest tests/runtime/core/boot/test_boot.py
"""

from __future__ import annotations

from pathlib import Path
import struct
import zlib

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/boot.c"

HARNESS = r"""
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifdef _WIN32
#include <direct.h>
#define mkdir_one(p) _mkdir(p)
#else
#define mkdir_one(p) mkdir(p, 0755)
#endif

static void rt_log(const char *f, ...) {
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    printf("log: ");
    vprintf(f, ap);
    printf("\n");
    __builtin_va_end(ap);
}
static void rt_fatal(const char *f, ...) {
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    printf("fatal: ");
    vprintf(f, ap);
    printf("\n");
    __builtin_va_end(ap);
    exit(3);
}
static int plat_file_mkdir_p(const char *path) {   // every parent, then the folder
    char p[1024];
    snprintf(p, sizeof p, "%s", path);
    for (char *s = p + 1; *s; s++)
        if (*s == '/' || *s == '\\') {
            char c = *s;
            *s = 0, mkdir_one(p), *s = c;
        }
    return mkdir_one(p) == 0 || errno == EEXIST;
}

// boot: each step printed
typedef struct Cpu Cpu;
typedef struct PlatThread PlatThread;
#define SDL_MESSAGEBOX_ERROR 16
static struct { const char *profile_base, *exefs, *gpu; int shot; } config = {"prof", "exefs", NULL, 0};
static struct { int npatch_sets; uint64_t patch_page; } game = {1, 0x1000};
static const void *rt_config_(void) { return &config; }
#define rt_config() ((const typeof(config) *)rt_config_())
#define rt_game() (&game)
static int lock_result = 1;
static int plat_file_lock(const char *p) { printf("lock %s\n", p); return lock_result; }
static int SDL_ShowSimpleMessageBox(int flags, const char *title, const char *msg, void *w) {
    (void)flags, (void)w;
    printf("box %s: %s\n", title, msg);
    return 1;
}
#define STEP(name) static void name(void) { printf(#name "\n"); }
STEP(check_npdm) STEP(presence_start) STEP(power_hold_start) STEP(vk_pipeline_async_enable) STEP(plugins_load)
STEP(rt_patches_init) STEP(seqwatch_init) STEP(impcensus_init) STEP(fncensus_init) STEP(plugins_game_loaded) STEP(hostfn_seal)
STEP(plugins_started) STEP(code_lock_start) STEP(vk_pipeline_prewarm) STEP(vk_pipeline_autosave) STEP(gfx_window_early)
static void ldr_load(const char *p) { printf("ldr_load %s\n", p); }
static void race_scene_init(uint64_t page) { printf("race_scene_init %#llx\n", (unsigned long long)page); }
static void cb_loader_ready(Cpu *c) { (void)c; }
static void cb_module_inits(Cpu *c) { (void)c; }
static void cb_module_finis(Cpu *c) { (void)c; }
static uint64_t hostfn_register(const char *name, void (*fn)(Cpu *)) { (void)fn; printf("hostfn %s\n", name); return 1; }
static void prewarm_main(void *arg) { (void)arg; }
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *name) {
    (void)fn, (void)arg;
    printf("thread %s\n", name);
    return (PlatThread *)&game;
}
static void plat_thread_join(PlatThread *t) { (void)t; printf("join prewarm\n"); }
typedef enum { VK_PREWARM_IDLE = 0, VK_PREWARM_LOADING, VK_PREWARM_PAIRS, VK_PREWARM_KEYS } VkPrewarmPhase;
typedef struct { VkPrewarmPhase phase; uint32_t done, total; } VkPrewarmProgress;
static int join_polls;   // how many plat_thread_join_ns calls return 0 before the prewarm thread finishes
static int join_calls;
static int plat_thread_join_ns(PlatThread *t, uint64_t ns) {
    (void)t, (void)ns;
    if (join_calls++ < join_polls) return 0;
    printf("join prewarm\n");
    return 1;
}
static void vk_pipeline_prewarm_progress(VkPrewarmProgress *out) {
    out->phase = VK_PREWARM_PAIRS;
    out->done = (uint32_t)(join_calls * 10);
    out->total = 100;
}
static void gfx_window_prewarm(int phase, uint32_t done, uint32_t total) {
    printf("gfx_window_prewarm %d %u/%u\n", phase, done, total);
}
static uint64_t plat_now_ms(void) { return 0; }
static uint64_t plat_process_uptime_ns(void) { return 0; }
static uint64_t kern_now_ns(void) { return 0; }
uint64_t rt_guest_start_ns;   // read by the kernel, which is not here
static void guest_main(Cpu *c) { (void)c; }
static void kern_run_on_guest_main(void (*fn)(Cpu *)) { (void)fn; printf("guest starts\n"); exit(0); }

#include "png.inc"
#include "boot.inc"

int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "png")) {   // argv: path w h; pixel (x, y) = (x, y, x ^ y, 255 - x)
        uint32_t w = (uint32_t)atoi(argv[3]), h = (uint32_t)atoi(argv[4]);
        uint8_t *px = malloc(4ull * w * h);
        for (uint32_t y = 0; y < h; y++)
            for (uint32_t x = 0; x < w; x++) {
                uint8_t *p = px + 4ull * (y * w + x);
                p[0] = (uint8_t)x, p[1] = (uint8_t)y, p[2] = (uint8_t)(x ^ y), p[3] = (uint8_t)(255 - x);
            }
        rt_write_png(argv[2], px, w, h);
        printf("returned\n");
    }
    if (!strcmp(s, "lock")) {
        lock_result = atoi(argv[2]);
        lock_profile();
        printf("plays\n");
    }
    if (!strcmp(s, "boot")) {
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "--shot")) config.shot = 1;
            else if (!strcmp(argv[i], "--null")) config.gpu = "null";
            else if (!strncmp(argv[i], "--polls=", 8)) join_polls = atoi(argv[i] + 8);
        }
        rt_boot();
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "png.inc": srccut.function(SOURCE, "static uint32_t crc32_update(")
        + srccut.function(SOURCE, "static void png_chunk(")
        + srccut.function(SOURCE, "void rt_write_png("),
        "boot.inc": "uint64_t cb_addr[3];\n"
        + srccut.function(SOURCE, "static void lock_profile(")
        + srccut.between(SOURCE, "#define PREWARM_UI_GRACE_NS", "void rt_boot(")
        + srccut.function(SOURCE, "void rt_boot("),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("boot"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    return r.stdout.splitlines() + ([f"exit {r.returncode}"] if r.returncode else [])


def read_png(path: Path) -> tuple[int, int, bytes]:
    """width, height and RGBA rows of a PNG with filter 0, every chunk's CRC checked."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, idat, w, h = 8, b"", 0, 0
    while at < len(data):
        (n,) = struct.unpack(">I", data[at : at + 4])
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + n]
        assert struct.unpack(">I", data[at + 8 + n : at + 12 + n])[0] == zlib.crc32(kind + body)
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
            assert body[8:] == bytes([8, 6, 0, 0, 0])  # 8-bit RGBA, no interlace
        if kind == b"IDAT":
            idat += body
        at += 12 + n
    raw = zlib.decompress(idat)  # checks the Adler-32 too
    row = 1 + 4 * w
    assert len(raw) == row * h and all(raw[y * row] == 0 for y in range(h))
    return w, h, b"".join(raw[y * row + 1 : (y + 1) * row] for y in range(h))


def pixels(w: int, h: int) -> bytes:
    return bytes(v for y in range(h) for x in range(w) for v in (x & 255, y & 255, (x ^ y) & 255, (255 - x) & 255))


@pytest.mark.parametrize(("w", "h"), [(3, 2), (200, 100)])  # one stored block; 80 100 bytes: two
def test_png_reads_back_exactly(exe: Path, tmp_path: Path, w: int, h: int) -> None:
    path = tmp_path / "shot.png"
    assert out(exe, "png", str(path), str(w), str(h)) == ["returned"]
    assert read_png(path) == (w, h, pixels(w, h))


def test_png_into_a_missing_folder_makes_it(exe: Path, tmp_path: Path) -> None:
    path = tmp_path / "run" / "NAME" / "shot.png"
    assert out(exe, "png", str(path), "2", "2") == ["returned"]
    assert read_png(path)[:2] == (2, 2)


def test_png_that_cannot_be_written_is_logged_and_the_run_goes_on(exe: Path, tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"")
    path = tmp_path / "file" / "shot.png"  # under a file: no folder can be made
    assert out(exe, "png", str(path), "2", "2") == [f"log: png: cannot write {path}", "returned"]


def test_a_held_profile_stops_the_second_game_with_a_box(exe: Path) -> None:
    msg = "Mario Kart World is already running from this folder. Close it before starting it again."
    assert out(exe, "lock", "0") == [
        "lock prof/instance.lock",
        f"box mkw-recomp: {msg}",
        f"fatal: boot: {msg} (prof/instance.lock is held)",
        "exit 3",
    ]


@pytest.mark.parametrize("result", ["1", "-1"])  # taken, or a lock that cannot be opened: played as before
def test_a_free_or_unusable_lock_plays(exe: Path, result: str) -> None:
    assert out(exe, "lock", result) == ["lock prof/instance.lock", "plays"]


def test_boot_order(exe: Path) -> None:
    steps = out(exe, "boot")
    assert steps[0] == "lock prof/instance.lock"
    at = steps.index
    assert at("seqwatch_init") < at("race_scene_init 0x1000")  # ff023bf7: it reads seqwatch's slots
    assert at("join prewarm") < at("vk_pipeline_autosave") < at("guest starts")  # #1071
    assert at("join prewarm") < at("code_lock_start") < at("guest starts")  # the GPU driver is loaded, no game code ran
    assert at("gfx_window_early") < at("guest starts")  # #36, #20: black before the game's first image
    assert "vk_pipeline_async_enable" in steps
    assert steps[-1] == "guest starts"


def test_a_shot_run_builds_pipelines_in_order(exe: Path) -> None:
    assert "vk_pipeline_async_enable" not in out(exe, "boot", "--shot")


def test_fast_prewarm_skips_progress_window(exe: Path) -> None:
    """A prewarm that finishes within the grace period opens no progress overlay (#1166)."""
    steps = out(exe, "boot")
    assert not any(s.startswith("gfx_window_prewarm") for s in steps)
    assert "gfx_window_early" in steps


def test_slow_prewarm_shows_progress_before_autosave_and_early_window(exe: Path) -> None:
    """A prewarm still running past the grace period draws live progress until it finishes (#1166)."""
    steps = out(exe, "boot", "--polls=2")
    at = steps.index
    assert steps.count("gfx_window_prewarm 2 10/100") == 1
    assert steps.count("gfx_window_prewarm 2 20/100") == 1
    assert at("gfx_window_prewarm 2 10/100") < at("gfx_window_prewarm 2 20/100")
    assert at("gfx_window_prewarm 2 20/100") < at("join prewarm") < at("vk_pipeline_autosave") < at("gfx_window_early")


def test_null_gpu_never_opens_prewarm_progress_window(exe: Path) -> None:
    steps = out(exe, "boot", "--null", "--polls=3")
    assert not any(s.startswith("gfx_window_prewarm") for s in steps)
    assert "join prewarm" in steps
