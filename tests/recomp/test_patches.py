"""recomp/patches.py's slot lines, the patch page's floats the runtime derives when the logic rate changes (fps-libres):

- a slot names its page offset, its rule (scale, lerp, decay) and the game's constant, and reaches patches.h as
  RT_PATCH_SLOTS with the rule's index (runtime/core/boot/gamelib.h RT_SLOT_*);
- an unknown rule, an offset outside the page or not 4-aligned, and a slot defined twice stop the generator.

Usage: uv run pytest tests/recomp/test_patches.py
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "recomp"))
import patches  # noqa: E402

MODS = [("main", 0x8000000, 0x100000)]


def table(tmp_path: Path, *lines: str) -> patches.Table:
    p = tmp_path / "p.txt"
    p.write_text("\n".join(lines) + "\n")
    return patches.load(p, MODS)


def test_slots_reach_the_header(tmp_path: Path) -> None:
    t = table(tmp_path, "slot 44 decay 3f7ae148", "slot 40 lerp 3e99999a")
    assert t.slots == [(0x40, "lerp", 0x3E99999A), (0x44, "decay", 0x3F7AE148)]
    h = patches.header_text(t, "marker")
    assert "#define RT_PATCH_SLOT_COUNT 2" in h
    assert "#define RT_PATCH_SLOTS(X) X(0x40, 1, 0x3e99999au) X(0x44, 2, 0x3f7ae148u)" in h


@pytest.mark.parametrize("line", ["slot 40 sqrt 3f800000", "slot 41 scale 3f800000", "slot 1000 scale 3f800000"])
def test_bad_slots_stop(tmp_path: Path, line: str) -> None:
    with pytest.raises(patches.PatchError):
        table(tmp_path, line)


def test_a_slot_twice_stops(tmp_path: Path) -> None:
    with pytest.raises(patches.PatchError, match="twice"):
        table(tmp_path, "slot 40 scale 3f800000", "slot 40 lerp 3e99999a")
