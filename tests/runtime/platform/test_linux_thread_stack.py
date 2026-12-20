"""Thread stacks on Linux (runtime/platform/linux.c plat_thread_new_ex, cut out with a harness): glibc puts a thread's
static TLS on the stack it is given, and the game's is 234 KiB, so a thread asking for 64 KiB (classic.c's live
switch, linux_sys.c's reaper) must still start. The harness carries 240 KiB of TLS. Linux only.

Usage: uv run pytest tests/runtime/platform/test_linux_thread_stack.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/linux.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <link.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PLAT_STACK_DEFAULT (16u << 20)
typedef void (*PlatThreadFn)(void *);
typedef struct PlatThread { pthread_t t; PlatThreadFn fn; void *arg; int bg; char name[16]; } PlatThread;
static int bg_self;
static __thread char big_tls[240 << 10];   // the game's static TLS is 234 KiB
static void *thread_main(void *p) {
    PlatThread *t = p;
    t->fn(t->arg);
    return NULL;
}
static void run(void *arg) { big_tls[0] = 1; *(int *)arg = 1; }

#include "stack.inc"

int main(void) {
    int ran = 0;
    PlatThread *t = plat_thread_new_ex(run, &ran, "small", 64 << 10);
    if (!t) { puts("a 64 KiB thread did not start"); return 1; }
    pthread_join(t->t, NULL);
    printf("ran %d\n", ran);
    return ran ? 0 : 1;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_small_stack_thread_starts(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    new_ex = text.index("PlatThread *plat_thread_new_ex(")
    start = text.find("static int tls_add(")  # the stack's TLS helpers, when the source has them
    cut = text[start if 0 <= start < new_ex else new_ex : text.index("\n}\n", new_ex) + 3]
    exe = srccut.build(tmp_path, HARNESS, {"stack.inc": cut}, flags=("-std=gnu11", "-Wall", "-pthread"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
