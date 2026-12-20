"""The host depth around a host function call (runtime/cpu/hostfn.c hostfn_tracked), cut from the source with model
guest threads:

- the call raises the calling thread's depth and lowers the depth of the thread that comes back, which a fiber switch
  may have changed (6de057f0: a fiber resumed on another thread left one thread's depth raised for ever and lowered
  the other's below zero); at depth 0 a pending preemption is let go on that thread.
- an override's original (hostfn_override_original, what call_original runs) is the runtime's own replacement under a
  plugin's override of a name the runtime replaces too (#1246: the game's nn::socket under MKWMP's override aborted),
  and the game's definition otherwise.

Usage: uv run pytest tests/runtime/cpu/test_hostfn.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/cpu/hostfn.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct Cpu { void *thread; } Cpu;
typedef void (*GuestFn)(Cpu *);
typedef struct { int depth, pending, left; } Thread;
static Thread threads[2];
static int *kern_host_depth(void *t) { return &((Thread *)t)->depth; }
static int kern_preempt_pending(void *t) { return ((Thread *)t)->pending; }
static void kern_host_left(void *t) { ((Thread *)t)->left++; }

#include "tracked.inc"

static void plain(Cpu *c) { (void)c; }
static void switch_to_fiber(Cpu *c) { c->thread = &threads[1]; }   // the fiber comes back on thread 1

int main(int argc, char **argv) {   // plain|fiber: one call from thread 0, whose depth was 0 and thread 1's 1
    threads[0].pending = threads[1].pending = 1;
    threads[1].depth = 1;
    Cpu c = {&threads[0]};
    hostfn_tracked(&c, argv[1][0] == 'f' ? switch_to_fiber : plain);
    printf("%d %d %d %d\n", threads[0].depth, threads[1].depth, threads[0].left, threads[1].left);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static inline void hostfn_tracked(")
    return srccut.build(tmp_path_factory.mktemp("hostfn"), HARNESS, {"tracked.inc": cut})


@pytest.mark.parametrize(
    ("call", "says"),
    [
        ("plain", "0 1 1 0"),  # back to 0 on its thread, which lets its preemption go
        ("fiber", "1 0 0 1"),  # 6de057f0: thread 1 comes back and is the one lowered
    ],
)
def test_the_depth_of_the_thread_that_comes_back(exe: Path, call: str, says: str) -> None:
    r = srccut.run(exe, call)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr


ORIGINAL = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct Cpu Cpu;
typedef void (*GuestFn)(Cpu *);
typedef struct { const char *name; GuestFn fn; } RtHostEntry;
static void own_socket(Cpu *c) { (void)c; }   // the runtime's replacement (a linked HOST_OVERRIDE)
static void mod_socket(Cpu *c) { (void)c; }   // a plugin's override over it
static const RtHostEntry table[] = {{"_ZN2nn6socket6SocketEiii", own_socket}};
static const RtHostEntry *ovr_start = table, *ovr_stop = table + 1;
static uint64_t hostfn_register(const char *name, GuestFn fn) { (void)name; return fn == own_socket ? 0x100 : 0x200; }

#include "original.inc"

int main(int argc, char **argv) {   // NAME own|mod: what that override's original runs, with the game's definition 0x7000
    GuestFn f = argv[2][0] == 'o' ? own_socket : mod_socket;
    printf("%#llx\n", (unsigned long long)hostfn_override_original(argv[1], f, 0x7000));
    (void)argc;
    return 0;
}
"""


@pytest.mark.parametrize(
    ("name", "fn", "says"),
    [
        ("_ZN2nn6socket6SocketEiii", "mod", "0x100"),  # #1246: under a mod's override, the runtime's replacement
        ("_ZN2nn6socket6SocketEiii", "own", "0x7000"),  # the runtime's own override keeps the game's definition
        ("_ZN2nn2os5SleepEv", "mod", "0x7000"),  # a mod's override of a name the runtime leaves to the game
    ],
)
def test_the_original_of_an_override(tmp_path: Path, name: str, fn: str, says: str) -> None:
    cut = srccut.function(SOURCE, "static GuestFn table_find(") + srccut.function(
        SOURCE, "uint64_t hostfn_override_original("
    )
    r = srccut.run(srccut.build(tmp_path, ORIGINAL, {"original.inc": cut}), name, fn)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stdout + r.stderr
