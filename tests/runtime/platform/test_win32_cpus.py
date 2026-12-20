"""plat_cpu_count in runtime/platform/win32.c, cut from the real source and built on any host against a scripted
GetActiveProcessorCount and GetProcessAffinityMask: Windows counts the logical processors the process may run on, as
linux.c does with sched_getaffinity. Before, a game started on 4 cores of 12 (start /affinity, a launcher, a job object)
sized its chunk threads, pipeline workers and texture threads for all 24 processors.

- unrestricted: all the processors of every group (GetProcessAffinityMask sees one group: a 128-processor machine
  counts 128, not its group's 64);
- restricted: the processors of the affinity mask;
- a process in more than one group (the masks come back 0) or a failed call: all the processors.

Usage: uv run pytest tests/runtime/platform/test_win32_cpus.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef unsigned long DWORD;
typedef uintptr_t DWORD_PTR;
typedef int BOOL;
typedef void *HANDLE;
#define ALL_PROCESSOR_GROUPS 0xffff

// the machine: its processors in all groups, and what GetProcessAffinityMask answers
static DWORD active;
static DWORD_PTR proc_mask, sys_mask;
static int call_ok;
#define MAYBE __attribute__((unused))   // a count that never asks for the mask leaves these unused
static DWORD GetActiveProcessorCount(unsigned short group) { return group == ALL_PROCESSOR_GROUPS ? active : 0; }
MAYBE static HANDLE GetCurrentProcess(void) { return (HANDLE)-1; }
MAYBE static BOOL GetProcessAffinityMask(HANDLE h, DWORD_PTR *proc, DWORD_PTR *sys) {
    (void)h;
    if (!call_ok) return 0;
    *proc = proc_mask, *sys = sys_mask;
    return 1;
}

#include "count.inc"

int main(int argc, char **argv) {
    if (argc < 5) return 2;
    active = strtoul(argv[1], NULL, 0);
    proc_mask = (DWORD_PTR)strtoull(argv[2], NULL, 0), sys_mask = (DWORD_PTR)strtoull(argv[3], NULL, 0);
    call_ok = atoi(argv[4]);
    printf("%u\n", plat_cpu_count());
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"count.inc": srccut.function(SOURCE, "uint32_t plat_cpu_count(void) {")}
    return srccut.build(tmp_path_factory.mktemp("cpus"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def count(exe: Path, active: int, proc: int, sys: int, ok: int = 1) -> int:
    r = srccut.run(exe, str(active), hex(proc), hex(sys), str(ok))
    assert r.returncode == 0, r.stdout + r.stderr
    return int(r.stdout)


def test_unrestricted_counts_every_group(exe: Path) -> None:
    assert count(exe, 24, 0xFFFFFF, 0xFFFFFF) == 24
    assert count(exe, 128, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF) == 128  # two groups of 64


def test_restricted_counts_the_affinity(exe: Path) -> None:
    assert count(exe, 24, 0xFF, 0xFFFFFF) == 8  # start /affinity FF: 4 cores with their SMT siblings
    assert count(exe, 24, 0x5, 0xFFFFFF) == 2


def test_unknown_masks_count_every_processor(exe: Path) -> None:
    assert count(exe, 128, 0, 0) == 128  # a process in more than one group
    assert count(exe, 24, 0xFF, 0xFFFFFF, ok=0) == 24  # the call failed
    assert count(exe, 0, 0, 0, ok=0) == 1  # nothing known: one
