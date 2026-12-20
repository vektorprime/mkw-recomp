"""recomp/logic_steps.py, the logichz set's constant sites, over a model main (ARM64 words encoded here):

- a MOVZ+MOVK pair is patched at its later instruction, a lone MOVZ (60.0) where it is, both loading the W register
  from LogicData's field through the same register;
- an ldr s from a data word loads the field instead and gives its base register its data page back; a constant whose
  address an ADD makes (loaded elsewhere) is skipped;
- an fmov takes x16 as scratch, x17 when the function uses x16, else a register dead after it (written before read
  in the straight line that follows, or reaching a bl unread), and is skipped when there is none;
- the field follows the constant (1/60 at 0, 60 at 4, 1/30 at 8, 30 at 12, 1/120 at 16, 59.99999 at 28, -1/60 at 32);
- a frame timer's add|sub w, w, #1 adds LogicData.frames60 (20) through a free scratch register instead: x16, x17,
  a countdown that sets the flags (subs) gets them from cmp + ccmp, so that an image without a 60 Hz frame takes
  the path of a step that did not count (still running, or negative before a b.lt over the store);
  a register dead after it, or its own destination when that is not its source (a branch ends the search), else
  x16 saved on the stack around the add; a csinc (cond ? wN : wM + 1) adds the frames to wM and selects;
- the per-step constants (lerp, decay, scale) load a patch page slot from 0x40, one per rule and value;
- a site whose replacement breaks the generator's flag rule (one flag word, the original's kind) is left out.

Usage: uv run pytest tests/recomp/test_logic_steps.py
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("capstone")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
import logic_steps  # noqa: E402
from patches import adrp  # noqa: E402

BASE = 0x7000000000
PAGE = "@page"


class Model:
    """What site_line reads of a main: its words, its base, the ref table and register use."""

    def __init__(self, words: dict[int, int], refs: list[tuple[int, int, str]], uses: set[str]) -> None:
        self.words, self.base, self.used = words, BASE, uses
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE ref(site INT, func INT, target INT, kind TEXT)")
        self.db.executemany("INSERT INTO ref VALUES (?, 0, ?, ?)", [(BASE + s, BASE + t, k) for s, t, k in refs])

    def word(self, off: int) -> int:
        return self.words.get(off, 0xD503201F)

    def uses(self, off: int, reg: str) -> bool:
        return reg in self.used


def line(m: Model, site: int, kind: str, const: str) -> tuple[str | None, str]:
    return logic_steps.site_line(m, {"site": f"main+{site:#x}", "kind": kind, "const": const, "clase": "STEP"})


def test_movz_movk_patches_the_later_instruction() -> None:
    # movz w9, #0x3c88, lsl #16 at 0x100; movk w9, #0x8889 at 0x104
    m = Model({0x100: 0x52A79109, 0x104: 0x72911129}, [], set())
    got, _ = line(m, 0x100, "movz+movk", "1/60")
    assert got.startswith("site logichz main 104 72911129 @page:x9 b9400129 ")  # ldr w9, [x9]


def test_movk_site_is_already_the_last() -> None:
    m = Model({0x200: 0x72A79109}, [], set())  # movk w9, #0x3c88, lsl #16 (the low MOVZ came before)
    got, _ = line(m, 0x200, "movz+movk", "1/30")
    assert got.startswith("site logichz main 200 72a79109 @page:x9 b9400929 ")  # ldr w9, [x9, #8]


def test_lone_movz_of_60() -> None:
    m = Model({0x300: 0x52A84E0F}, [], set())  # movz w15, #0x4270, lsl #16
    got, _ = line(m, 0x300, "movz", "60")
    assert got.startswith("site logichz main 300 52a84e0f @page:x15 b94005ef ")  # ldr w15, [x15, #4]


def test_load_restores_its_base_register() -> None:
    data = 0x2D26E90
    m = Model({0x400: 0xBD4E9103}, [(0x400, data, "ldst")], set())  # ldr s3, [x8, #0xe90]
    got, _ = line(m, 0x400, "load", "1/60")
    back = adrp(BASE + 0x400, BASE + (data & ~0xFFF), 8)
    assert got.startswith(f"site logichz main 400 bd4e9103 @page:x8 bd400103 {back:08x} ")


def test_load_through_add_is_skipped() -> None:
    m = Model({0x500: 0x91000108}, [(0x500, 0x2D26E90, "add")], set())
    got, why = line(m, 0x500, "load", "1/60")
    assert got is None and "add" in why


@pytest.mark.parametrize(("used", "scratch"), [(set(), 16), ({"x16"}, 17)])
def test_fmov_takes_a_free_scratch_register(used: set[str], scratch: int) -> None:
    m = Model({0x600: 0x1E27D000}, [], used)  # fmov s0, #30.0
    got, _ = line(m, 0x600, "fmov", "30")
    assert got.startswith(f"site logichz main 600 1e27d000 @page:x{scratch} {0xBD400C00 | scratch << 5:08x} ")


def test_fmov_without_a_free_scratch_is_skipped() -> None:
    m = Model({0x600: 0x1E27D000}, [], {"x16", "x17"})
    got, why = line(m, 0x600, "fmov", "30")
    assert got is None and "x16 and x17" in why


def test_fmov_takes_a_register_written_before_it_is_read() -> None:
    # fmov s0, #30.0; str w9, [x19] (x9 read: live); mov w10, #5 (x10 written first: dead)
    m = Model({0x600: 0x1E27D000, 0x604: 0xB9000269, 0x608: 0x528000AA}, [], {"x16", "x17"})
    got, _ = line(m, 0x600, "fmov", "30")
    assert got.startswith("site logichz main 600 1e27d000 @page:x10 bd400d40 ")


def iline(m: Model, site: int, form: str) -> tuple[str | None, str]:
    return logic_steps.interval_line(m, {"site": f"main+{site:#x}", "form": form, "note": "test"})


def test_interval_counter_load_reads_the_60_hz_frames() -> None:
    m = Model({0x700: 0xB9400A61}, [], set())  # ldr w1, [x19, #8]
    got, _ = iline(m, 0x700, "load60")
    assert got.startswith("site logichz main 700 b9400a61 @page:x1 b9401421 ")  # ldr w1, [x1, #20]


def test_interval_to_float_reads_the_unrounded_frames() -> None:
    m = Model({0x800: 0x1E2202A0}, [], set())  # scvtf s0, w21
    got, _ = iline(m, 0x800, "scvtf")
    assert got.startswith("site logichz main 800 1e2202a0 @page:x16 bd401a00 ")  # ldr s0, [x16, #24]


def test_float_load_then_same_register_conversion() -> None:
    m = Model({0x900: 0xBD400AA0, 0x918: 0x5E21D800}, [], set())  # ldr s0, [x21, #8]; scvtf s0, s0
    load, _ = iline(m, 0x900, "loadf x10")
    conv, _ = iline(m, 0x918, "scvtf-same")
    assert load.startswith("site logichz main 900 bd400aa0 @page:x10 bd401940 ")  # ldr s0, [x10, #24]
    assert conv.startswith("site logichz main 918 5e21d800 1e204000 ")  # fmov s0, s0


def test_phive_grid_rate_mov_immediate() -> None:
    m = Model({0x500: 0x12B7B208}, [], set())  # mov w8, #0x426fffff (orr): phive's grid rate 59.999996
    got, _ = line(m, 0x500, "movz", "59.99999")
    assert got.startswith("site logichz main 500 12b7b208 @page:x8 b9401d08 ")  # ldr w8, [x8, #28]


def test_minus_one_sixtieth() -> None:
    m = Model({0x600: 0x72A79109}, [], set())  # movk w9, #0x3c88... as -1/60's high half is 0xbc88
    got, _ = line(m, 0x600, "movz+movk", "-1/60")
    assert got.startswith("site logichz main 600 72a79109 @page:x9 b9402129 ")  # ldr w9, [x9, #32]


def test_frame_timer_adds_the_60_hz_frames() -> None:
    m = Model({0x700: 0x11000508, 0x704: 0x51000529}, [], set())  # add w8, w8, #1; sub w9, w9, #1
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x16 b9401610 0b100108 ")  # add w8, w8, w16
    got, _ = logic_steps.tick_line(m, {"site": "main+0x704", "note": "timer"})
    assert got.startswith("site logichz main 704 51000529 @page:x16 b9401610 4b100129 ")  # sub w9, w9, w16
    m.used = {"x16"}
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert " @page:x17 b9401631 0b110108 " in got


def test_frame_timer_in_a_function_using_x16_and_x17() -> None:
    # add w8, w8, #1; str w8, [x19, #16]; bl: x16 reaches the call unread (a call or its veneer clobbers it)
    m = Model({0x700: 0x11000508, 0x704: 0xB9001268, 0x708: 0x94000000}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x16 b9401610 0b100108 ")  # add w8, w8, w16
    # the same with mov w9, #5 first: x9 is written before anything reads it
    m = Model({0x700: 0x11000508, 0x704: 0x528000A9}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x9 b9401529 0b090108 ")  # add w8, w8, w9
    # add w10, w8, #1 and nothing dead after it: its own destination, ldr w10, frames60; add w10, w8, w10
    m = Model({0x700: 0x1100050A}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 1100050a @page:x10 b940154a 0b0a010a ")
    # add w8, w8, #1; b.eq: the paths after the branch are not known and wD == wN, so x16 is saved on the stack
    m = Model({0x700: 0x11000508, 0x704: 0x54000000}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 f81f0ff0 @page:x16 b9401610 0b100108 f84107f0 ")


def test_a_countdown_that_sets_the_flags_takes_the_idle_path_on_an_image_without_a_frame() -> None:
    # subs w8, w8, #1; mov w17, #5 (x17 dead): clz w17, w8; orr w16, w17, w16, lsl #5; lsr w16, w16, #5;
    # subs w8, w8, w16 subtracts frames60 | (w8 == 0), one flag word of the same kind as the original
    m = Model({0x700: 0x71000508, 0x704: 0x528000B1}, [], set())
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 71000508 @page:x16 b9401610 5ac01111 2a101630 53057e10 6b100108 ")
    # subs w9, w8, #1: its own destination holds clz(w8)
    m = Model({0x700: 0x71000509}, [], set())
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert " 5ac01109 2a101530 53057e10 6b100109 " in got


@pytest.mark.parametrize(("frames", "count", "result"), [(1, 5, 4), (1, 0, -1), (0, 5, 5), (0, 0, -1), (0, -3, -3)])
def test_the_countdown_subtracts_one_only_on_a_frame_or_at_zero(frames: int, count: int, result: int) -> None:
    clz = 32 if count == 0 else 32 - (count & 0xFFFFFFFF).bit_length()
    assert count - (((frames << 5) | clz) >> 5) == result


def test_a_conditional_increment_adds_the_frames_then_selects() -> None:
    m = Model({0x700: 0x1A88C528}, [], set())  # csinc w8, w9, w8, gt
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    # add w16, w8, w16; csel w8, w9, w16, gt
    assert got.startswith("site logichz main 700 1a88c528 @page:x16 b9401610 0b100110 1a90c128 ")


def test_a_replacement_keeps_to_one_flag_word_of_the_original_kind() -> None:
    m = Model({}, [], set())
    # subs w8, w8, #1 -> clz; orr; lsr; subs w8, w8, w16: one flag word, the same kind
    ok = "site logichz main 700 71000508 @page:x16 b9401610 5ac01111 2a101630 53057e10 6b100108"
    assert logic_steps.flags_fit(m, ok) == ""
    # -> cmp w16, #0; ccmp w8, w16, #0, ne; sub: two flag words (what recomp/gen.py rejects)
    two = "site logichz main 700 71000508 @page:x16 b9401610 7100021f 7a501100 4b100108"
    assert "several flag words" in logic_steps.flags_fit(m, two)
    # add w8, w8, #1 -> adds w8, w8, w16: the original writes no flags
    assert "writes flags" in logic_steps.flags_fit(m, "site logichz main 700 11000508 @page:x16 b9401610 2b100108")


def test_a_skip_row_makes_no_line() -> None:
    m = Model({0x700: 0x11000508}, [], set())
    lines, made = logic_steps.frames_lines(m, [{"site": "main+0x700", "form": "skip", "kind": "-", "value": "-",
                                               "note": "a register with two roles"}])
    assert lines == [] and made == []


def test_a_counter_by_two_is_not_a_tick() -> None:
    m = Model({0x700: 0x11000908}, [], set())  # add w8, w8, #2
    got, why = logic_steps.tick_line(m, {"site": "main+0x700", "note": "x"})
    assert got is None and "#1" in why


def test_per_step_constants_share_a_slot_per_rule_and_value() -> None:
    m = Model({0x800: 0x1E2C1000, 0x804: 0x1E2C1001, 0x808: 0x1E2C1002}, [], set())  # fmov s0|s1|s2, #0.5
    rows = [{"site": f"main+{a:#x}", "form": f, "kind": "fmov", "value": "0.5", "note": "n"}
            for a, f in ((0x800, "lerp"), (0x804, "lerp"), (0x808, "decay"))]
    slots, made = logic_steps.frames_lines(m, rows)
    assert slots == ["slot 40 lerp 3f000000", "slot 44 decay 3f000000"]
    assert [line.split()[5:7] for line, _ in made] == [["@page:x16", "bd404200"], ["@page:x16", "bd404201"],
                                                       ["@page:x16", "bd404602"]]  # ldr sN, [x16, #0x40|#0x44]


def test_a_table_of_constants_moves_to_consecutive_slots() -> None:
    # adrp x27, page of 0x2000; add x27, x27, #0x30: a two-entry table [0.0667, 0.02] read as [x27, w9, uxtw #2]
    page = adrp(BASE + 0x900, BASE + 0x2000, 27)
    words = {0x900: page, 0x904: 0x91000000 | 0x30 << 10 | 27 << 5 | 27, 0x2030: 0x3D889A03, 0x2034: 0x3CA3D70A}
    m = Model(words, [], set())
    rows = [{"site": "main+0x800", "form": "scale", "kind": "fmov", "value": "0.5", "note": "n"},
            {"site": "main+0x904", "form": "scale2", "kind": "table", "value": "0.0667,0.02", "note": "g"}]
    m.words[0x800] = 0x1E2C1000  # fmov s0, #0.5
    slots, made = logic_steps.frames_lines(m, rows)
    assert slots == ["slot 40 scale 3f000000", "slot 44 scale2 3d889a03", "slot 48 scale2 3ca3d70a"]
    assert made[1][0].startswith(f"site logichz main 900 {page:08x} @page:x27 ")
    assert made[2][0].split()[5] == f"{0x91000000 | 0x44 << 10 | 27 << 5 | 27:08x}"  # add x27, x27, #0x44
    rows[1]["value"] = "0.0667,0.03"
    assert "entry 1 is 0.0199999996" in logic_steps.frames_lines(m, rows)[1][1][1]


def test_a_hoisted_page_load_with_no_free_register_goes_through_its_own_and_gives_it_back() -> None:
    # adrp x14, page of 0x3000 at 0x900; ... ldr s0, [x14, #0x8c0] at 0x950 (main+0x205e50); every candidate in use
    page = adrp(BASE + 0x900, BASE + 0x3000, 14)
    m = Model({0x900: page, 0x950: 0xBD48C1C0}, [], {"x16", "x17"})
    m.func = lambda off: (0x800, 0xA00)
    m.word = lambda off: m.words.get(off, 0x8B0F0129 if off > 0x950 else 0xD503201F)  # add x9..x15 after: all read
    got, why = logic_steps.site_line(m, {"site": "main+0x950", "kind": "load", "const": "0.7", "clase": "STEP",
                                         "field": 0x50})
    assert why == "" and got.split()[5:8] == ["@page:x14", "bd4051c0", f"{adrp(BASE + 0x950, BASE + 0x3000, 14):08x}"]
