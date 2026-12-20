"""tools/analisis/bin/argtrace.py, the census of a pointer argument and the values loaded from it across functions,
over a model module (ARM64 words encoded here) and symbol database:

- the pointer's accesses in the seed and the uses of a followed field (an add carries it, a compare uses it);
- a callee that gets the pointer in an argument register (BL) is walked one level deeper; one not called is not;
- a virtual call through this's vtable resolves through the seed's vtable column (--this-slot), and a call through an
  unknown register is reported as unresolved.

argtrace.py is run from its text with __file__ in the repo (its ROOT, fields.py and recomp/nso.py), so a copy with a
fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_argtrace.py
"""

from __future__ import annotations

import sqlite3
import struct
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("capstone")
pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/argtrace.py"
BASE = 0x8000000
COLUMN = 0x9000000  # the seed's class vtable column (data)
RET, NOP = 0xD65F03C0, 0xD503201F


def ldr_x(t: int, n: int, off: int) -> int:
    return 0xF9400000 | (off // 8) << 10 | n << 5 | t


def ldr_w(t: int, n: int, off: int) -> int:
    return 0xB9400000 | (off // 4) << 10 | n << 5 | t


def ldr_s(t: int, n: int, off: int) -> int:
    return 0xBD400000 | (off // 4) << 10 | n << 5 | t


def add_w(d: int, n: int, imm: int) -> int:
    return 0x11000000 | imm << 10 | n << 5 | d


def cmp_w(n: int, imm: int) -> int:
    return 0x71000000 | imm << 10 | n << 5 | 31


def mov(d: int, m: int) -> int:
    return 0xAA0003E0 | m << 16 | d


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


def blr(n: int) -> int:
    return 0xD63F0000 | n << 5


# Each function 0x40 bytes, padded with nops; the pointer arrives in x1 and is kept in x19 across calls.
F = {
    # this->vcall(P) through slot 0x10; P's field 8 added to; callee(P); an indirect call through x9 (unknown)
    "seed": [
        mov(19, 1),
        ldr_x(8, 0, 0),
        ldr_x(8, 8, 0x10),
        blr(8),
        mov(1, 19),
        ldr_w(2, 1, 8),
        add_w(3, 2, 1),
        bl(0x1C, 0x40),
        mov(1, 19),
        blr(9),
        RET,
    ],  # fmt: skip
    "callee": [ldr_w(4, 1, 8), cmp_w(4, 1), RET],
    "virt": [ldr_s(0, 1, 0), RET],
    "unreached": [ldr_w(2, 1, 8), RET],
}
ORDER = ["seed", "callee", "virt", "unreached"]


def at(name: str) -> int:
    return BASE + 0x40 * ORDER.index(name)


def image() -> bytes:
    out = b""
    for name in ORDER:
        words = F[name] + [NOP] * (16 - len(F[name]))
        out += b"".join(struct.pack("<I", w) for w in words)
    return out


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = ModuleType("argtrace_under_test")
    mod.__file__ = str(SOURCE)
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    img = image()
    monkeypatch.setattr(mod, "Nso", lambda _path: SimpleNamespace(image=bytearray(img)))
    return mod


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "bindb.sqlite"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE module (name TEXT, base INTEGER)")
        c.execute("CREATE TABLE func (addr INTEGER, end INTEGER, module TEXT, name TEXT)")
        c.execute("CREATE TABLE fptr (vtable INTEGER, slot INTEGER, target INTEGER)")
        c.execute("CREATE TABLE ref (func INTEGER, target INTEGER)")
        c.execute("CREATE TABLE call (caller INTEGER, target INTEGER)")
        c.execute("INSERT INTO module VALUES ('main', ?)", (BASE,))
        c.executemany("INSERT INTO func VALUES (?, ?, 'main', NULL)", [(at(f), at(f) + 0x40) for f in ORDER])
        c.executemany("INSERT INTO fptr VALUES (?, ?, ?)",
                      [(COLUMN, COLUMN + 0xF0, at("seed")), (COLUMN, COLUMN + 0x10, at("virt"))])  # fmt: skip
    c.close()
    return path


def run(tool: ModuleType, db: Path, tmp_path: Path, monkeypatch, capsys, *args: str) -> list[str]:  # noqa: ANN001
    monkeypatch.setattr(sys, "argv", ["argtrace.py", *args, "--db", str(db), "--exefs", str(tmp_path)])
    tool.main()
    return capsys.readouterr().out.splitlines()


def test_walks_callees_and_this_vcalls(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "main+0x0", "--field", "8", "--this-slot", "0xf0")
    assert out[:4] == [
        "main+0x0  depth 0",
        "    main+0x14  P     ldr w2 [P,#0x8] size 4",
        "    main+0x18  V     add w3, w2, #1",
        "main+0x40  depth 1  from main+0x0",
    ]
    assert "    main+0x44  V     cmp w4, #1" in out
    assert "main+0x80  depth 1  from main+0x0" in out  # the vcall, resolved through the seed's column
    assert "    main+0x80  P     ldr s0 [P,#0x0] size 4" in out
    assert not any(line.startswith("main+0xc0") for line in out)  # never called with the pointer
    assert "3 functions, depth 1, 2 use a followed value, 1 indirect calls unresolved:" in out
    assert out[-1] == "    main+0x24 in main+0x0: unknown"


def test_without_this_slot_the_vcall_is_unresolved(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "main+0x0", "--field", "8")
    assert "2 functions, depth 1, 2 use a followed value, 2 indirect calls unresolved:" in out
