"""tools/analisis/bin/twin.py, a function of one game version found in another, over two model modules (ARM64 words
encoded here) and their symbol databases:

- moved code whose BL, ADRP and :lo12: offsets changed is the same function (exact twin), and an address inside it
  maps to the same offset;
- code with an instruction more (recompiled) is found by sequence similarity, and the address keeps its instruction;
- two equal copies in the new version are "ambiguous", and code that matches nothing is "none".

twin.py is run from its text with __file__ in the repo (its ROOT and recomp/nso.py), so a copy with a fix undone
(tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_twin.py
"""

from __future__ import annotations

import sqlite3
import struct
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/twin.py"
BASE = 0x8000000
RET, NOP = 0xD65F03C0, 0xD503201F


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


def adrp(d: int, page: int) -> int:
    return 0x90000000 | (page & 3) << 29 | (page >> 2 & 0x7FFFF) << 5 | d


def ldr_x(t: int, n: int, off: int) -> int:
    return 0xF9400000 | (off // 8) << 10 | n << 5 | t


def movz(d: int, imm: int) -> int:
    return 0xD2800000 | imm << 5 | d


def body(k: int, page: int, lo12: int) -> list[int]:
    """A function of 20 words whose code depends on k; its addresses on page and lo12."""
    return [adrp(8, page), ldr_x(8, 8, lo12)] + [movz(i % 8, k * 100 + i) for i in range(16)] + [bl(0, 0x40), RET]


OLD = {"moved": body(1, 5, 0x10), "grown": body(2, 5, 0x18), "twice": body(3, 5, 0x20), "alone": body(4, 5, 0x28)}
NEW = {
    "pad": [NOP] * 20,
    "moved": body(1, 9, 0x30),
    "twice": body(3, 9, 0x38),
    "grown": body(2, 9, 0x40)[:10] + [movz(7, 999)] + body(2, 9, 0x40)[10:],  # one instruction more
    "twice2": body(3, 9, 0x48),
}


def build(tmp: Path, name: str, funcs: dict[str, list[int]]) -> tuple[Path, bytes, dict[str, int]]:
    img, at = b"", {}
    for f, words in funcs.items():
        at[f] = BASE + len(img)
        img += b"".join(struct.pack("<I", w) for w in words)
    path = tmp / f"{name}.sqlite"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE module (name TEXT, base INTEGER)")
        c.execute("CREATE TABLE func (addr INTEGER, end INTEGER, module TEXT)")
        c.execute("INSERT INTO module VALUES ('main', ?)", (BASE,))
        c.executemany("INSERT INTO func VALUES (?, ?, 'main')", [(at[f], at[f] + 4 * len(w)) for f, w in funcs.items()])
    c.close()
    return path, img, at


@pytest.fixture
def versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, dict, dict]:
    mod = ModuleType("twin_under_test")
    mod.__file__ = str(SOURCE)
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    old_db, old_img, old_at = build(tmp_path, "old", OLD)
    new_db, new_img, new_at = build(tmp_path, "new", NEW)
    paths = {100: (old_db, tmp_path / "old"), 190: (new_db, tmp_path / "new")}
    images = {str(tmp_path / "old"): old_img, str(tmp_path / "new"): new_img}
    monkeypatch.setattr(mod, "version_paths", lambda n: paths[n])
    monkeypatch.setattr(mod, "Nso", lambda p: SimpleNamespace(image=bytearray(images[p])))
    return mod, old_at, new_at


def run(mod: ModuleType, monkeypatch, capsys, *addrs: str) -> list[list[str]]:  # noqa: ANN001
    monkeypatch.setattr(sys, "argv", ["twin.py", *addrs, "--min", "0.8"])
    mod.main()
    return [line.split("\t") for line in capsys.readouterr().out.splitlines()]


def rel(a: int) -> str:
    return f"main+{a - BASE:#x}"


def test_moved_code_is_an_exact_twin(versions, monkeypatch, capsys) -> None:  # noqa: ANN001
    mod, old, new = versions
    out = run(mod, monkeypatch, capsys, rel(old["moved"]), rel(old["moved"] + 8))
    assert out == [
        [rel(old["moved"]), rel(new["moved"]), "1.00"],
        [rel(old["moved"] + 8), rel(new["moved"] + 8), "1.00"],
    ]


def test_grown_code_is_found_and_keeps_the_instruction(versions, monkeypatch, capsys) -> None:  # noqa: ANN001
    mod, old, new = versions
    (line,) = run(mod, monkeypatch, capsys, rel(old["grown"] + 4 * 12))  # after the inserted word: one later
    assert line[1] == rel(new["grown"] + 4 * 13)
    assert float(line[2]) > 0.9


def test_ambiguous_and_none(versions, monkeypatch, capsys) -> None:  # noqa: ANN001
    mod, old, _ = versions
    out = run(mod, monkeypatch, capsys, rel(old["twice"]), rel(old["alone"]))
    assert out[0][1] == "ambiguous: 2"
    assert out[1][1] == "none"
