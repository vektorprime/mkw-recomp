"""The write watch on Linux (runtime/platform/linux_mem.c, built alone with test_linux_mem_written.c): a resetting scan
never misses a written page and reports a never-written one at most once, a read is no write, and a peek reports only
written pages. Run with the fast reset scan (MKW_WW_FAST=1, kernel 6.10+: the protection bit alone) and without it.
Linux only.

Usage: uv run pytest tests/runtime/platform/test_linux_mem_written.py
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CC = shutil.which("clang") or shutil.which("cc")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("written") / "t_written"
    plat = ROOT / "runtime/platform"
    subprocess.run(
        [CC, "-O1", "-Wall", "-Werror", "-I", str(plat), "-I", str(ROOT / "runtime"),
         str(plat / "linux_mem.c"), str(plat / "linux_share.c"), str(ROOT / "tests/runtime/platform/test_linux_mem_written.c"),
         "-o", str(out)],
        check=True,
    )  # fmt: skip
    return out


@pytest.mark.skipif(not sys.platform.startswith("linux") or not CC, reason="Linux only, needs a C compiler")
@pytest.mark.parametrize("fast", ["1", "0"])
def test_written(exe: Path, fast: str) -> None:
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, env={"MKW_WW_FAST": fast})
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().endswith("ok")
