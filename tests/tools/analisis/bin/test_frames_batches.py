"""tools/analisis/bin/frames_batches.py, the readings of the open batches, over a batch folder written here:

- a reading with a row per site and known verdicts passes; one that misses a site, has an unknown verdict or a LERP
  without its constant's site is refused, with the line;
- a row for a site found while reading (not in the batch) is accepted;
- two readings that disagree on a site are listed by --compare, and the cog table says which batches are open.

Usage: uv run pytest tests/tools/analisis/bin/test_frames_batches.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools/analisis/bin"))
import frames_batches  # noqa: E402

IN = "site\tform\tfunction\tvalue\tfield\tcensus\n"
OUT = "site\tverdict\tconst_site\tkind\tvalue\tnote\n"


@pytest.fixture
def batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "docs/logic-hz/190"
    d.mkdir(parents=True)
    (d / "d01.in.tsv").write_text(IN + "main+0x100\tcount\tmain+0x80\t-\t0x10\tstep calls=9 frames=9\n"
                                  "main+0x200\tlerp\tmain+0x180\t0.1\t0x20\tnever\n")  # fmt: skip
    (d / "d02.in.tsv").write_text(IN + "main+0x300\tcount\tmain+0x280\t-\t0x30\tstep calls=9 frames=9\n")
    monkeypatch.setattr(frames_batches, "ROOT", tmp_path)
    return d


def test_a_whole_reading_passes(batches: Path) -> None:
    (batches / "d01.maintainers.tsv").write_text(OUT + "main+0x100\tTICK\t-\t-\t-\ttimer\n"
                                                 "main+0x200\tLERP\tmain+0x1f8\tfmov\t0.1\tsmoothing\n"
                                                 "main+0x104\tTICK\t-\t-\t-\tEXTRA: its other arm\n")  # fmt: skip
    assert frames_batches.check("190") == []


def test_a_broken_reading_is_refused_with_its_line(batches: Path) -> None:
    (batches / "d01.someone.tsv").write_text(OUT + "main+0x200\tLERP\t-\t-\t-\tno constant\n"
                                             "main+0x100\tMAYBE\t-\t-\t-\tx\n")  # fmt: skip
    got = "\n".join(frames_batches.check("190"))
    assert "d01.someone.tsv:2: a LERP gives const_site" in got
    assert "d01.someone.tsv:3: site main+0x... and a verdict" in got
    assert "no row for main+0x100" in got


def test_disagreements_and_the_table(batches: Path) -> None:
    (batches / "d01.a.tsv").write_text(OUT + "main+0x100\tTICK\t-\t-\t-\tx\nmain+0x200\tOUT\t-\t-\t-\tx\n")
    (batches / "d01.b.tsv").write_text(OUT + "main+0x100\tOUT\t-\t-\t-\ty\nmain+0x200\tOUT\t-\t-\t-\tx\n")
    got = frames_batches.compare("190", "d01")
    assert len(got) == 1 and got[0].startswith("main+0x100\ta: TICK")

    class Cog:
        text = ""

        def outl(self, s: str) -> None:
            self.text += s + "\n"

    cog = Cog()
    frames_batches.emit(cog, "190")
    assert "1 of 2 batches read, 1 sites open." in cog.text
    assert "| [d02](d02.in.tsv) | count | every step | 1 | **open** |" in cog.text
