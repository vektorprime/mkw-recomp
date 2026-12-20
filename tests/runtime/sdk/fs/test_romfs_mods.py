"""The mods' RomFS overlays in runtime/sdk/fs/romfs.c (overlay_load_as), cut from the real source and run on a mod folder
made here, with a one-file RomFS stood in for the index:

- a mod that fits this copy of the game (a replaced file with the right original, an added file with "-") is loaded;
- a mod from the Mods page made for another game version, naming a file this RomFS lacks (#1221, #1141, #1210: a
  1.8.0 mod's general_format.Product_180 on a 1.9.0 copy), or replacing a file whose original differs, is left out
  with a log line and none of its files, and the next mod still loads: the game starts without it;
- the same mismatch in one of our own overlays (resolution, language) stays fatal.

Usage: uv run pytest tests/runtime/sdk/fs/test_romfs_mods.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/romfs.c"

GAME_FILE = "System/A.bin"
ORIG = "a" * 64  # the game's copy of GAME_FILE
MOD_SHA = "b" * 64  # every mod file's SHA-256 here (sha_range stands in)

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define ADDED UINT64_MAX
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
#define rt_fatal(...) (printf("FATAL "), printf(__VA_ARGS__), putchar('\n'), exit(3))
typedef FILE PlatFile;
typedef struct { uint64_t name, size; } Entry;
typedef struct { uint32_t volume, pad; uint64_t file_id, size, write_time, create_time; } Identity;
typedef struct { uint64_t index, size; char *path, *name; Identity id; unsigned ord; } Overlay;
static Overlay *overlays;
static size_t noverlay, overlay_cap;
static unsigned load_seq;
static const uint64_t file_count = 1;
static void need(int c, const char *m) { if (!c) rt_fatal("RomFS: %s", m); }
static int romfs_path_valid_relative(const char *p) { return *p && *p != '/'; }
static uint64_t lower(const char *p) { return strcmp(p, "System/A.bin") <= 0 ? 0 : 1; }
static Entry entry(uint64_t i) { (void)i; Entry e = {0}; return e; }
static const char *entry_name(Entry e) { (void)e; return "System/A.bin"; }
static void sha_row(uint64_t i, char hex[65]) { (void)i; memset(hex, 'a', 64); hex[64] = 0; }
static PlatFile *open_read(const char *p) { return fopen(p, "rb"); }
static Identity identity_of(PlatFile *f) { Identity id = {0}; fseek(f, 0, SEEK_END); id.size = ftell(f); return id; }
static void sha_range(PlatFile *f, uint64_t o, uint64_t n, char hex[65], int x) {
    (void)f; (void)o; (void)n; (void)x; memset(hex, 'b', 64); hex[64] = 0;
}
static void plat_file_close(PlatFile *f) { fclose(f); }
static double now_s(void) { return 0; }
#include "cut.c"
int main(int argc, char **argv) {
    for (int k = 1; k + 1 < argc; k += 2) overlay_load_as(argv[k + 1], argv[k][0] == 'm');
    for (size_t k = 0; k < noverlay; k++) printf("OVERLAY %s\n", overlays[k].name);
    return 0;
}
"""


def cut() -> str:
    return srccut.between(SOURCE, "// A mod from the Mods page", "static int overlay_order(")


def mod(root: Path, name: str, rows: list[tuple[str, str]]) -> str:
    """A mod folder whose manifest lists each (path, original SHA-256) with a 3-byte file."""
    d = root / name / "romfs"
    lines = []
    for path, orig in rows:
        (d / path).parent.mkdir(parents=True, exist_ok=True)
        (d / path).write_bytes(b"mod")
        lines.append(f"{path}\t3\t{MOD_SHA}\t{orig}\n")
    (d / "manifest.tsv").write_text("".join(lines))
    return str(d)


def test_mods_that_fit_and_that_do_not(tmp_path: Path) -> None:
    fits = mod(tmp_path, "fits", [(GAME_FILE, ORIG), ("System/New.bin", "-")])
    other = mod(tmp_path, "other", [(GAME_FILE, ORIG), ("System/Product_180.sarc.zs", ORIG)])
    changed = mod(tmp_path, "changed", [(GAME_FILE, "c" * 64)])
    exe = srccut.build(tmp_path, HARNESS, {"cut.c": cut()})
    r = srccut.run(exe, "m", other, "m", changed, "m", fits)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout.splitlines()
    assert [ln for ln in out if ln.startswith("OVERLAY")] == [f"OVERLAY {GAME_FILE}", "OVERLAY System/New.bin"]
    left = [ln for ln in out if ln.startswith("mods: ")]
    assert len(left) == 2 and f"{other} left out" in left[0] and "Product_180" in left[0]
    assert f"{changed} left out" in left[1]


def test_our_own_overlay_stays_fatal(tmp_path: Path) -> None:
    other = mod(tmp_path, "res", [("System/Product_180.sarc.zs", ORIG)])
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"cut.c": cut()}), "o", other)
    assert r.returncode == 3 and "FATAL" in r.stdout and "which the RomFS lacks" in r.stdout, r.stdout
