"""runtime/cpu/cpu.h's RtImports: the game code of mkwgame.dll (-DRT_GAME_IMPORTS) calls the runtime through a table
the runtime fills when it loads the library (core/boot/gamelib.c), not through an import of mkw.exe. Windows resolves
an import by the executable's file name, and a renamed mkw.exe (AMD Adrenalin gives game profiles only to longer
names, #1283) loaded the library against another runtime or none.

Here game code that calls all eight services is built as a shared library with the real cpu.h: it must leave none of
them undefined (nothing to import), and a host that fills the table the way gamelib.c does sees each call arrive.

Usage: uv run pytest tests/runtime/cpu/test_cpu.py
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/cpu/cpu.h"

SERVICES = ("rt_dispatch", "rt_sj_owner", "rt_spin_gate", "rt_svc", "rt_udf", "rt_ticks", "rt_fpcr_directed",
            "fnprof_hit")  # fmt: skip

GAME = r"""
#include "cpu.h"
volatile int g_fnprof = 1;
uint8_t rt_patch_on[1];
RtImports rt_imports;
__attribute__((visibility("default"))) RtImports *mkwgame_imports(void) { return &rt_imports; }
static void body(Cpu *c) { (void)c; }
__attribute__((visibility("default"))) uint64_t game_code(Cpu *c) {
    FN_ENTER(0x1000);
    rt_dispatch(c);
    rt_sj_owner(c, body, 1, 2);
    rt_spin_gate(c, 3);
    rt_svc(c, 4, 5);
    c->fpcr = RT_FPCR_RMODE;
    rt_fpcr_sync(c);
    if (c->x[0] == 99) rt_udf(c, 6);
    return rt_ticks();
}
"""

HOST = r"""
#include <dlfcn.h>
#include <stdio.h>
#include "cpu.h"
static int calls;
void rt_dispatch(Cpu *c) { (void)c; calls++; }
void rt_sj_owner(Cpu *c, GuestFn body, uint64_t lo, uint64_t hi) { body(c); calls += lo == 1 && hi == 2; }
void rt_spin_gate(Cpu *c, uint64_t head) { (void)c; calls += head == 3; }
void rt_svc(Cpu *c, uint32_t imm, uint64_t pc) { (void)c; calls += imm == 4 && pc == 5; }
void rt_udf(Cpu *c, uint64_t pc) { (void)c; (void)pc; for (;;) {} }
uint64_t rt_ticks(void) { calls++; return 42; }
void rt_fpcr_directed(const Cpu *c) { (void)c; calls++; }
void fnprof_hit(uint64_t addr, uint64_t lr, uint64_t x0) { (void)lr; (void)x0; calls += addr == 0x1000; }
int main(int argc, char **argv) {
    (void)argc;
    void *lib = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!lib) return printf("%s\n", dlerror()), 1;
    RtImports *(*imports)(void) = (RtImports *(*)(void))dlsym(lib, "mkwgame_imports");
    uint64_t (*game)(Cpu *) = (uint64_t (*)(Cpu *))dlsym(lib, "game_code");
    *imports() = (RtImports)RT_IMPORTS_INIT;
    static Cpu c;
    uint64_t t = game(&c);
    printf("ticks %llu calls %d\n", (unsigned long long)t, calls);
    return 0;
}
"""


@pytest.mark.skipif(os.name == "nt", reason="dlopen: POSIX hosts (the DLL's imports are checked below)")
def test_game_code_reaches_the_runtime_through_its_table(tmp_path: Path) -> None:
    cc = shutil.which("clang")   # cpu.h is clang's (__builtin_bitreverse64), as the game code's build
    if not cc:
        pytest.skip("clang builds the game code")
    (tmp_path / "game.c").write_text(GAME)
    (tmp_path / "host.c").write_text(HOST)
    inc = f"-I{SOURCE.parent}"
    lib = tmp_path / "game.so"
    common = ["-std=gnu11", "-O1", "-fvisibility=hidden", inc]
    subprocess.run([cc, *common, "-DRT_GAME_IMPORTS", "-fPIC", "-shared", "-o", lib, tmp_path / "game.c"], check=True)
    undefined = subprocess.run(["nm", "-D", "--undefined-only", lib], capture_output=True, text=True, check=True).stdout
    assert not [s for s in SERVICES if s in undefined.split()], undefined   # nothing imported from the executable
    host = tmp_path / "host"
    subprocess.run([cc, *common, "-o", host, tmp_path / "host.c", "-ldl"], check=True)
    r = srccut.run(host, str(lib))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "ticks 42 calls 7"   # the seven reached (rt_udf only on x0 99)


def test_the_windows_library_imports_nothing_from_the_executable(tmp_path: Path) -> None:
    """The same game code as a Windows DLL (MinGW's libraries, clang for x86_64-w64-windows-gnu): linked with no import
    library of mkw.exe, it names no module but Windows' own and exports the table's entry."""
    cc, mingw, objdump = shutil.which("clang"), shutil.which("x86_64-w64-mingw32-gcc"), shutil.which("llvm-objdump")
    if os.name == "nt":
        mingw = shutil.which("gcc")
    if not cc or not mingw or not objdump:
        pytest.skip("clang, MinGW's libraries and llvm-objdump are needed to build and read a Windows DLL")
    kernel32 = Path(subprocess.check_output([mingw, "-print-file-name=libkernel32.a"], text=True).strip()).resolve()
    libgcc = Path(subprocess.check_output([mingw, "-print-libgcc-file-name"], text=True).strip()).resolve()
    (tmp_path / "game.c").write_text(GAME.replace('__attribute__((visibility("default")))', "__declspec(dllexport)"))
    dll = tmp_path / "game.dll"
    subprocess.run([cc, "--target=x86_64-w64-windows-gnu", f"--sysroot={kernel32.parent.parent}", f"-L{libgcc.parent}",
                    "-fuse-ld=lld", "-std=gnu11", "-O1", "-DRT_GAME_IMPORTS", f"-I{SOURCE.parent}", "-shared", "-o",
                    dll, tmp_path / "game.c"], check=True)  # fmt: skip
    dump = subprocess.run([objdump, "-p", dll], capture_output=True, text=True, check=True).stdout
    modules = [line.split(":", 1)[1].strip().lower() for line in dump.splitlines() if "DLL Name:" in line]
    assert modules and "mkw.exe" not in modules, modules
    assert "mkwgame_imports" in dump
