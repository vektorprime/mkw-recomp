"""tools/tests/layout.py writes the paths of the READMEs it generates with / on every host: a Path prints with
backslashes on Windows, so the title, the link to the source folder and the subfolders' rows came out that way there,
every README of the mirror read as stale and the pre-commit hook refused every commit (08/12/2026).

These pass on Linux with or without the fix; on Windows they fail without it.

Usage: uv run pytest tests/tools/tests/test_layout.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/tests/layout.py"


@pytest.fixture(scope="module")
def layout() -> ModuleType:
    spec = importlib.util.spec_from_file_location("layout", SOURCE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_title_and_links_use_slashes(layout: ModuleType) -> None:
    head = layout.readme(ROOT / "tests/runtime/gfx/vk/exec").split("| File |")[0]
    assert head.startswith("# tests/runtime/gfx/vk/exec\n")
    assert "Tests of [`runtime/gfx/vk/exec/`](../../../../../runtime/gfx/vk/exec/)" in head
    assert "([tests/README.md](../../../../README.md))" in head
    assert "\\" not in head


def test_subfolder_rows_use_slashes(layout: ModuleType) -> None:
    assert "| [exec/](exec/) | Tests of `runtime/gfx/vk/exec/` |" in layout.readme(ROOT / "tests/runtime/gfx/vk")
