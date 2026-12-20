"""tools/analisis/bin/bindb.py's ADRP references, over model code (ARM64 words encoded here):

- every load of a page kept in a register counts, also past the first and further than 4 instructions (fps-libres
  10/12/2026: 78 loads of 1/60 in MKW 1.9.0 were missing from the census and stayed unpatched);
- the page register stops counting once something writes it (a load into it), a call clobbers it, or the code leaves.

bindb.py is run from its text with __file__ in the repo, so a copy with a fix undone (tools/tests/undo_fix.py) is
what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_bindb.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

np = pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/bindb.py"
BASE = 0x8000000
PAGE = 0x8010000
NOP, RET = 0xD503201F, 0xD65F03C0
FMUL = 0x1E210800  # fmul s0, s0, s1


def adrp(d: int, at: int, page: int) -> int:
    delta = (page >> 12) - (at >> 12)
    return 0x90000000 | (delta & 3) << 29 | (delta >> 2 & 0x7FFFF) << 5 | d


def ldr_s(t: int, n: int, off: int) -> int:
    return 0xBD400000 | (off // 4) << 10 | n << 5 | t


def ldr_x(t: int, n: int, off: int) -> int:
    return 0xF9400000 | (off // 8) << 10 | n << 5 | t


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


@pytest.fixture
def bindb() -> ModuleType:
    mod = ModuleType("bindb_under_test")
    mod.__file__ = str(SOURCE)
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    return mod


def refs(bindb: ModuleType, code: list[int]) -> set[tuple[int, int]]:
    words = np.array(code, dtype=np.uint32)
    pcs = BASE + 4 * np.arange(len(words), dtype=np.int64)
    return {(s - BASE, t - PAGE) for s, t, _ in bindb.adrp_refs(words, pcs)}


def test_every_load_of_a_kept_page(bindb: ModuleType) -> None:
    code = [adrp(8, BASE, PAGE), ldr_s(0, 8, 0xE90)] + [FMUL] * 10 + [ldr_s(1, 8, 0xE90), ldr_s(2, 8, 0x58C), RET]
    assert refs(bindb, code) == {(4, 0xE90), (4 * 12, 0xE90), (4 * 13, 0x58C)}


def test_a_write_ends_the_page(bindb: ModuleType) -> None:
    code = [adrp(8, BASE, PAGE), ldr_x(8, 8, 0x10), ldr_s(0, 8, 0xE90), RET]
    assert refs(bindb, code) == {(4, 0x10)}


def test_a_call_ends_a_scratch_page_and_keeps_a_saved_one(bindb: ModuleType) -> None:
    code = [adrp(8, BASE, PAGE), adrp(19, BASE + 4, PAGE), bl(BASE + 8, BASE + 0x100),
            ldr_s(0, 8, 0xE90), ldr_s(1, 19, 0x58C), RET]
    assert refs(bindb, code) == {(16, 0x58C)}


def test_ret_ends_the_page(bindb: ModuleType) -> None:
    code = [adrp(8, BASE, PAGE), RET, ldr_s(0, 8, 0xE90), NOP]
    assert refs(bindb, code) == set()
