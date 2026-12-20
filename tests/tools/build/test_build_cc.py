"""How tools/build/build.py splits a compiler command (cc_argv): by Windows' rules on a Windows host, so the path of
llvm-mingw's clang keeps its backslashes; split by POSIX rules it lost them, the light flags' probe could not start the
compiler and every Windows-host build stopped before compiling (FileNotFoundError, 08/12/2026).

Usage: uv run pytest tests/tools/build/test_build_cc.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
import build  # noqa: E402

CLANG = r"C:\mkw\build\win\llvm-mingw\bin\x86_64-w64-mingw32-clang"


def test_windows_rules_keep_backslashes() -> None:
    assert build.cc_argv(CLANG, windows=True) == [CLANG]
    assert build.cc_argv(f"{CLANG} -v", windows=True) == [CLANG, "-v"]


def test_posix_rules_elsewhere() -> None:
    assert build.cc_argv("ccache clang", windows=False) == ["ccache", "clang"]
    assert build.cc_argv("'/opt/llvm 22/bin/clang'", windows=False) == ["/opt/llvm 22/bin/clang"]


def test_windows_target_compiler_whole_on_this_host() -> None:
    # the compiler --target windows names, split as ninja_file splits it for the probe: one path, on any host
    assert build.cc_argv(build.WINDOWS.cc) == [build.WINDOWS.cc]
