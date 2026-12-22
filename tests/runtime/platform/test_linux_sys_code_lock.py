"""plat_code_lock of runtime/platform/linux_sys.c, cut from the real source: the pages of a library's code that were used
stay in RAM, whatever the kernel wants to drop; the others are not read for it, and the library's data is left alone.
plat_code_load reads all of the code of the library an address is in.

The kernel is asked to drop the library's pages with MADV_PAGEOUT, as it does by itself when memory is short; a locked
range refuses. mincore tells which pages are in RAM, /proc/self/smaps which ranges are locked.

Usage: uv run pytest tests/runtime/platform/test_linux_sys_code_lock.py
"""

from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

import srccut

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux's mlock2 and /proc")

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/linux_sys.c"

# 4 MiB of constants stand for the code (one read-only segment is as good as another) and 1 MiB of written data
LIBRARY = """
__attribute__((aligned(4096))) const unsigned char code[4 << 20] = {1};
__attribute__((aligned(4096))) unsigned char data[1 << 20] = {1};
"""

HARNESS = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>

#include "lock.inc"

enum { SIZE = 4 << 20, HALF = SIZE / 2 };

static int resident(const unsigned char *p, size_t n) {   // pages of [p, p + n) in RAM
    static unsigned char v[SIZE / 4096];
    int c = 0;
    if (mincore((void *)(uintptr_t)p, n, v)) return -1;
    for (size_t i = 0; i < n / 4096; i++) c += v[i] & 1;
    return c;
}

static void drop(const unsigned char *p) {   // asked again: a page just used is not on the kernel's lists yet
    for (int i = 0; i < 100 && !madvise((void *)(uintptr_t)p, SIZE, MADV_PAGEOUT) && resident(p, SIZE); i++) usleep(2000);
}

static int locked(const void *p) {   // "lo" in the VmFlags of p's mapping
    FILE *f = fopen("/proc/self/smaps", "r");
    char l[512];
    int in = 0, r = -1;
    unsigned long a, b;
    while (f && fgets(l, sizeof l, f)) {
        if (sscanf(l, "%lx-%lx ", &a, &b) == 2) in = (uintptr_t)p >= a && (uintptr_t)p < b;
        else if (in && !strncmp(l, "VmFlags:", 8)) r = strstr(l, " lo") != NULL;
    }
    if (f) fclose(f);
    return r;
}

int main(int argc, char **argv) {
    char why[160] = "";
    if (argc > 3) {   // a limit too small for the library
        struct rlimit r = {64 << 10, 64 << 10};
        setrlimit(RLIMIT_MEMLOCK, &r);
    }
    void *lib = dlopen(argv[1], RTLD_NOW);
    const unsigned char *code = lib ? dlsym(lib, "code") : NULL, *data = lib ? dlsym(lib, "data") : NULL;
    if (!code || !data) return printf("no library: %s\n", dlerror()), 1;
    madvise((void *)(uintptr_t)code, SIZE, MADV_RANDOM);   // no read around a fault: only the pages used come in
    volatile unsigned sum = 0;
    for (size_t i = 0; i < SIZE; i += 4096) sum += code[i];   // only pages this process has mapped are dropped
    drop(code);
    printf("before %d\n", resident(code, SIZE));
    uint64_t n = atoi(argv[2]) ? plat_code_lock(why, sizeof why) : 0;
    printf("covers %d\nwhy %s\n", n >= SIZE, why);
    printf("locked code %d data %d\n", locked(code), locked(data));
    for (size_t i = 0; i < HALF; i += 4096) sum += code[i];
    if (atoi(argv[2]) == 2) printf("loaded %d\n", plat_code_load(data) >= SIZE);   // any address in it
    int used = resident(code, HALF), rest = resident(code + HALF, HALF);
    drop(code);
    printf("used %d rest %d\nkept %d\n", used, rest, resident(code, HALF));
    return 0;
}
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, Path]]:
    out = tmp_path_factory.mktemp("code_lock")
    cut = srccut.between(
        SOURCE, "typedef struct { uint64_t bytes, refused; int err; } CodeLock;", "// ---- machine load"
    )
    exe = srccut.build(out, HARNESS, {"lock.inc": cut})
    (out / "lib.c").write_text(LIBRARY, encoding="utf-8")
    (ROOT / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as disk:  # /tmp is often a tmpfs, whose pages have no file
        lib = Path(disk) / "lib.so"
        subprocess.run(
            [srccut.compiler(), "-shared", "-fPIC", str(out / "lib.c"), "-o", str(lib)], check=True, timeout=30
        )
        with lib.open("rb") as f:
            os.fsync(f.fileno())  # a page still to be written is not dropped
        yield exe, lib


USED = 512  # half of 4 MiB, in 4 KiB pages
FEW = USED // 4  # the kernel reads some 30 pages past a range in use, and as many may stay when it drops one


def run(built: tuple[Path, Path], *args: str) -> dict[str, str]:
    exe, lib = built
    r = subprocess.run([str(exe), str(lib), *args], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stdout + r.stderr
    return {k: v for k, _, v in (line.partition(" ") for line in r.stdout.splitlines())}


def droppable(built: tuple[Path, Path]) -> dict[str, str]:
    """The same without the lock; skips where the kernel or the file system keeps the pages anyway (tmpfs)."""
    r = run(built, "0")
    if int(r["before"]) >= FEW or int(r["kept"]) >= FEW:
        pytest.skip("the kernel does not drop this file's pages when asked")
    return r


def test_used_code_stays_in_ram(built: tuple[Path, Path]) -> None:
    assert droppable(built)["locked"] == "code 0 data 0"
    r = run(built, "1")
    assert r["covers"] == "1" and r["why"] == ""
    assert int(r["kept"]) == USED


def test_unused_code_is_not_read_and_data_is_left_alone(built: tuple[Path, Path]) -> None:
    droppable(built)
    r = run(built, "1")
    used, _, rest = r["used"].split()
    assert int(used) == USED and int(rest) < FEW
    assert r["locked"] == "code 1 data 0"


def test_a_low_limit_is_told_and_harmless(built: tuple[Path, Path]) -> None:
    r = run(built, "1", "low")
    if r["covers"] == "1":
        pytest.skip("this user may lock without limit")
    assert "refused" in r["why"] and "ulimit -l" in r["why"]
    assert r["used"].startswith(f"{USED} ")


def test_loaded_code_is_all_in_ram_and_stays(built: tuple[Path, Path]) -> None:
    droppable(built)
    r = run(built, "2")
    assert r["loaded"] == "1" and r["used"] == f"{USED} rest {USED}"  # the half nothing used is in RAM too
    assert int(r["kept"]) == USED and r["locked"] == "code 1 data 0"
