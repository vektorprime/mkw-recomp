"""tools/docs/perf_runs.py, the runs of docs/project/performance.tsv, over a model issue folder and TSV:

- `add N` writes one row per version and GPU of the issue's game logs, the longest race of each, with the form's CPU
  only on the author's GPU (#868: one thread with logs from 0.1.18 to 0.1.23 and another player's RTX 3060 Laptop),
  and skips setup and launcher logs;
- the file is kept sorted by version (pre-release, numbered, source) and then by internal resolution, and --check
  refuses a row out of order or with text in a number column;
- the summary names a card once whatever its driver calls it.

Until 09/12/2026 performance.md was a hand-written Markdown table (perf_table.py only sorted it) and reports closed as
duplicates never reached it (#1143 #1185).

Usage: uv run pytest tests/tools/docs/test_perf_runs.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/docs/perf_runs.py"

FORM = "# #9 perf:\n\n### Version\n\n0.1.23\n\n### GPU and driver\n\nRTX 5070, 621.47\n\n### CPU and RAM\n\nRyzen 9 5950X, 32 GB\n\n"


def log(version: str, gpu: str, race_windows: int, lines: int = 1440) -> str:
    out = [
        rf"[host] log: C:\R\logs/mkw.log (MKW Recomp {version})",
        f"[host] vk: using gpu 0: {gpu}",
        f"[host] resolution: {lines} lines (3D {lines}, screen {lines}, docked)",
        "[host] race: in a race at the start of IsSequenceFlag",
    ]
    out += ["[host] game: speed 0.90x over 5.0 s (270 frames, 0 interval changes, MKW_FPS 60)"] * race_windows
    out.append(
        "[host] frametime: exit: 900 frames in 15.0 s, mean 55.0 fps, 1% low 30.0 fps, over 25 ms 9, 50 ms 1, 100 ms 0"
    )
    return "\n".join(out) + "\n"


@pytest.fixture
def tool(tmp_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("perf_runs_under_test", SOURCE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.DATA = tmp_path / "performance.tsv"
    mod.ISSUES = tmp_path / "issues"
    mod.dump([])
    return mod


def test_add_makes_a_row_per_version_and_gpu(tool: ModuleType) -> None:
    d = tool.ISSUES / "9"
    d.mkdir(parents=True)
    (d / "issue.md").write_text(FORM, encoding="utf-8")
    (d / "00-mkw.log").write_text(log("0.1.22", "NVIDIA GeForce RTX 5070", 2), encoding="utf-8")
    (d / "01-mkw.log").write_text(log("0.1.22", "NVIDIA GeForce RTX 5070", 6), encoding="utf-8")
    (d / "02-mkw.log").write_text(log("0.1.23", "NVIDIA GeForce RTX 5070", 3), encoding="utf-8")
    (d / "03-mkw.log").write_text(log("0.1.23", "NVIDIA GeForce RTX 3060 Laptop GPU", 1, 1080), encoding="utf-8")
    (d / "04-setup.log").write_text(log("0.1.23", "NVIDIA GeForce RTX 9999", 9), encoding="utf-8")
    tool.add(9, [], "")
    rows = tool.load()
    got = [(r["version"], r["gpu"], r["race_s"], r["cpu"]) for r in rows]
    assert got == [
        ("0.1.22", "NVIDIA GeForce RTX 5070", "30", "Ryzen 9 5950X, 32 GB"),
        ("0.1.23", "NVIDIA GeForce RTX 3060 Laptop GPU", "5", ""),
        ("0.1.23", "NVIDIA GeForce RTX 5070", "15", "Ryzen 9 5950X, 32 GB"),
    ]
    assert all(r["source"] == "#9" and r["race_speed"] == "0.90" for r in rows)
    assert tool.errors(rows) == []


def test_check_refuses_disorder_and_text_in_numbers(tool: ModuleType) -> None:
    def r(version: str, lines: str, fps: str = "60") -> dict[str, str]:
        return {**dict.fromkeys(tool.COLUMNS, ""), "version": version, "lines": lines, "fps_mean": fps, "source": "#1"}

    ordered = [
        r("pre-release", "720"),
        r("0.1.6", "1080"),
        r("0.1.10", "720"),
        r("0.1.10", "1440"),
        r("source abc", "720"),
    ]
    assert tool.errors(ordered) == []
    assert tool.errors(ordered[::-1]) == [
        "rows out of order: uv run tools/docs/perf_runs.py add rewrites the file sorted"
    ]
    assert tool.errors([r("0.1.6", "1080", "~48")]) == ["line 2: not a number in fps_mean"]


def test_short_gpu_names_a_card_once(tool: ModuleType) -> None:
    assert tool.short_gpu("AMD Radeon RX 9070 XT (RADV GFX1201)") == tool.short_gpu("RX 9070 XT") == "RX 9070 XT"
    assert tool.short_gpu("AMD Custom GPU 0932 (RADV VANGOGH)") == "Steam Deck"
    assert tool.short_gpu("NVIDIA GeForce RTX 3060 Laptop GPU") == "RTX 3060 Laptop"
    assert tool.short_gpu("Radeon 660M") == "Radeon 660M"


def test_emit_rl_lists_one_group_gpus_by_reviews(tool: ModuleType, tmp_path: Path) -> None:
    # 09/12/2026: RecompLauncher's 1907 reviews reach the page only as aggregates, from their own TSV
    tool.RL = tmp_path / "rl.tsv"
    head = "group\tname\treviews\tproblems_pct\truns\trace_speed\tslow_pct\tfps_mean\tfps_low1\n"
    tool.RL.write_text(
        head + "gpu\tRTX 3060\t5\t20\t3\t0.98\t33\t52\t29\ngpu\tRTX 5070\t9\t10\t4\t1.00\t0\t60\t50\n"
        "version\t0.1.23\t14\t11\t0\t\t\t\t\n",
        encoding="utf-8",
    )

    class Cog:
        lines: list[str] = []

        def outl(self, s: str) -> None:
            self.lines.append(s)

    cog = Cog()
    tool.emit_rl(cog, "gpu")
    assert [ln.split(" | ")[0] for ln in cog.lines[2:]] == ["| RTX 5070", "| RTX 3060"]
    cog.lines.clear()
    tool.emit_rl(cog, "version")
    assert cog.lines[2] == "| 0.1.23 | 14 | 11 % | 0 |  |  |  |  |"


def test_emit_names_tied_versions_in_one_order(tmp_path: Path) -> None:
    # 18/12/2026: "0.1.26" and "0.1.26-dirty" share a sort key, and the set they came from gave them in hash order, so
    # the summary changed from one run to the next and CI's docs check failed on a page that was up to date
    import subprocess
    import sys

    script = tmp_path / "emit.py"
    script.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('p', {str(SOURCE)!r}); m = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(m)\n"
        "row = dict.fromkeys(m.COLUMNS, ''); row['gpu'] = 'RX 9060 XT'\n"
        "m.load = lambda *a: [{**row, 'version': v} for v in ('0.1.23', '0.1.26-dirty', '0.1.26')]\n"
        "class C:\n    def outl(self, s): print(s)\n"
        "m.emit(C())\n",
        encoding="utf-8",
    )
    outs = {
        subprocess.run(
            [sys.executable, str(script)], capture_output=True, text=True, check=True, env={"PYTHONHASHSEED": str(s)}
        ).stdout
        for s in range(12)
    }
    assert len(outs) == 1, outs


def test_add_with_a_log_keeps_the_other_rows_and_the_note(tool: ModuleType) -> None:
    # 18/12/2026: `add 600 --log` for one new comment removed the thread's other rows and charlye30's note
    d = tool.ISSUES / "9"
    d.mkdir(parents=True)
    (d / "issue.md").write_text(FORM, encoding="utf-8")
    (d / "00-mkw.log").write_text(log("0.1.22", "NVIDIA GeForce RTX 5070", 2), encoding="utf-8")
    tool.add(9, [], "PGO build")
    new = d / "05-mkw.log"
    new.write_text(log("0.1.23", "NVIDIA GeForce RTX 3060", 3), encoding="utf-8")
    tool.add(9, [new], "")
    again = d / "06-mkw.log"
    again.write_text(log("0.1.22", "NVIDIA GeForce RTX 5070", 4), encoding="utf-8")
    tool.add(9, [again], "")
    got = [(r["version"], r["gpu"], r["race_s"], r["note"]) for r in tool.load()]
    assert got == [
        ("0.1.22", "NVIDIA GeForce RTX 5070", "20", "PGO build"),
        ("0.1.23", "NVIDIA GeForce RTX 3060", "15", ""),
    ]
