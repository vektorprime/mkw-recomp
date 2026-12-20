"""runtime/core/diag/fncensus.c, the census of listed functions (MKW_FN_CENSUS), cut from the source and run without
the game:

- a function called on every frame counts one frame hit per frame, however many calls a frame makes;
- one called on a few frames counts those frames and its first and last; one never called prints 0;
- a call to a function outside the list counts nothing, and the file is written by fncensus_write.

Usage: uv run pytest tests/runtime/core/diag/test_fncensus.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/diag/fncensus.c"

HARNESS = r"""
#include <inttypes.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { const char *name; uint64_t base, size; } RtLoaded;
static struct { uint64_t frames; } gfx_counters;
static const char *list_path;
static const char *cfg_get(const char *n) { return strcmp(n, "MKW_FN_CENSUS") ? NULL : list_path; }
static RtLoaded mainmod = {"main", 0x7000000000ull, 0x4000000};
static const RtLoaded *ldr_module(int i) { (void)i; return &mainmod; }
static void rt_fnprof_set(int on) { (void)on; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { (void)f; exit(2); }
static int plat_file_replace(const char *a, const char *b) { return rename(a, b) == 0; }
#include "fncensus.inc"

int main(int argc, char **argv) {
    (void)argc;
    list_path = argv[1];
    fncensus_init();
    for (uint64_t fr = 1; fr <= 10; fr++) {
        gfx_counters.frames = fr;
        fncensus_hit(0x7000000100ull);   // every frame, three times
        fncensus_hit(0x7000000100ull);
        fncensus_hit(0x7000000100ull);
        if (fr == 3 || fr == 7) fncensus_hit(0x7000000200ull);   // an event
        fncensus_hit(0x7000000300ull);   // not listed
    }
    fncensus_write();
    return 0;
}
"""


def test_calls_and_frames(tmp_path: Path) -> None:
    src = SOURCE.read_text()
    cut = src[src.index("#define HSIZE") :]
    exe = srccut.build(tmp_path, HARNESS, {"fncensus.inc": cut})
    lst = tmp_path / "list.txt"
    lst.write_text("# candidates\nmain+0x100\tper step\nmain+0x200\nmain+0x400\n")
    r = srccut.run(exe, str(lst))
    assert r.returncode == 0, r.stderr
    rows = {line.split("\t")[0]: line.split("\t")[1:] for line in (tmp_path / "list.txt.out").read_text().splitlines()
            if not line.startswith("#")}
    assert rows == {"main+0x100": ["30", "10", "1", "10", "10"], "main+0x200": ["2", "2", "3", "7", "10"],
                    "main+0x400": ["0", "0", "0", "0", "10"]}
