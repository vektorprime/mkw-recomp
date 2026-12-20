"""tools/run/why.sh, the gate the game-run shell scripts source, in a model tree (tools/run/why.sh, a stand-in
tools/runner/need.py, build/cap) so its paths from BASH_SOURCE resolve there:

- under Claude Code (CLAUDECODE=1) a run without MKW_RUN_WHY stops, naming the captures a replay could use instead;
  with it, need.py check runs on the run's name (MKW_RUN_NAME first, else the script's argument) and a refusal stops
  the run.
- a replay or a probe (--probe-*) skips need.py: they are the out-of-game checks it sends runs to.
- by hand nothing is asked; whoever gives MKW_RUN_WHY has it appended to build/run/why.log with the run's name.

Usage: uv run pytest tests/tools/run/test_why.py
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="a bash script for Linux")

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/why.sh"

# need.py: says how it was called and exits with NEED_EXIT
NEED = 'import os, sys\nprint("need", *sys.argv[1:])\nsys.exit(int(os.environ.get("NEED_EXIT", "0")))\n'


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "tools/run").mkdir(parents=True)
    (tmp_path / "tools/runner").mkdir()
    shutil.copy(SOURCE, tmp_path / "tools/run/why.sh")
    (tmp_path / "tools/runner/need.py").write_text(NEED, encoding="utf-8")
    return tmp_path


def source(tree: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """`. tools/run/why.sh ARGS` from a script, then "ran" when it let the run go on."""
    base = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "CLAUDECODE", "NEED_"))}
    base["PYTHON"] = sys.executable
    script = f'. "{tree}/tools/run/why.sh" {" ".join(args)}; echo ran\n'
    return subprocess.run(["bash", "-c", script, "race.sh"], env={**base, **env}, capture_output=True, text=True,
                          timeout=30, check=False)  # fmt: skip


def test_an_agent_run_without_why_stops_and_names_the_captures(tree: Path) -> None:
    r = source(tree, "r1", CLAUDECODE="1")
    assert r.returncode == 1 and "ran" not in r.stdout
    assert "a run needs MKW_RUN_WHY" in r.stderr and "captures here: none" in r.stderr
    (tree / "build/cap/gp1").mkdir(parents=True)
    (tree / "build/cap/menu").mkdir()
    assert "captures here: gp1 menu ;" in source(tree, "r1", CLAUDECODE="1").stderr


def test_an_agent_run_goes_through_need(tree: Path) -> None:
    r = source(tree, "r1", CLAUDECODE="1", MKW_RUN_WHY="expect 20 ms")
    assert r.returncode == 0 and r.stdout.splitlines() == ["need check r1", "ran"]
    r = source(tree, "r1", CLAUDECODE="1", MKW_RUN_WHY="expect 20 ms", MKW_RUN_NAME="named")
    assert r.stdout.splitlines()[0] == "need check named"
    r = source(tree, "r1", CLAUDECODE="1", MKW_RUN_WHY="expect 20 ms", NEED_EXIT="1")
    assert r.returncode == 1 and "ran" not in r.stdout


def test_by_hand_nothing_is_asked(tree: Path) -> None:
    r = source(tree, "r1")
    assert r.returncode == 0 and r.stdout.splitlines() == ["ran"]
    assert not (tree / "build/run/why.log").exists()


def test_the_reason_is_logged(tree: Path) -> None:
    source(tree, "r1", MKW_RUN_WHY="first")
    source(tree, "r2", CLAUDECODE="1", MKW_RUN_WHY="second", MKW_RUN_NAME="named")
    rows = [line.split("\t")[1:] for line in (tree / "build/run/why.log").read_text(encoding="utf-8").splitlines()]
    assert rows == [["r1", "first"], ["named", "second"]]


def test_a_replay_skips_need(tree: Path) -> None:
    # win.sh replay starts `run --replay CAP`: the replay is the out-of-game check need.py points to, so a refusing
    # need.py does not stop it (it stopped the replay of #1188 on the Windows PC, 09/12/2026); MKW_RUN_WHY still goes.
    r = source(tree, "--replay", CLAUDECODE="1", MKW_RUN_WHY="expect the ref", NEED_EXIT="1")
    assert r.returncode == 0 and r.stdout.splitlines() == ["ran"]
    assert "--replay\texpect the ref" in (tree / "build/run/why.log").read_text(encoding="utf-8")


def test_a_probe_skips_need(tree: Path) -> None:
    # win.sh run --probe-astc: a probe starts no game, it is an out-of-game check too (11/12/2026, refused as a run)
    r = source(tree, "--probe-astc", CLAUDECODE="1", MKW_RUN_WHY="expect the copy for BC arrays", NEED_EXIT="1")
    assert r.returncode == 0 and r.stdout.splitlines() == ["ran"]
    r = source(tree, "--play", CLAUDECODE="1", MKW_RUN_WHY="a run", NEED_EXIT="1")
    assert r.returncode == 1 and "ran" not in r.stdout
