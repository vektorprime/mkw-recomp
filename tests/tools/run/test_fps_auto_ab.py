"""tools/run/fps_auto_ab.py on main's own fps_auto.c: the fixed cases give the controller's known answers (#1247's
hitch among 22 ms frames never forces 20 fps since #1260; steady 35 ms frames settle at 20, 80 ms at 15), and --flat
replaces only the held frames of the span it names.
Why: the tool decides between competing PRs of the controller; its harness must reproduce the controller's tests first.

Usage: uv run pytest tests/tools/run/test_fps_auto_ab.py
"""

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/run"))

import fps_auto_ab  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("cc"), reason="needs a C compiler (cc)")


def test_fixed_cases_on_head(tmp_path: Path) -> None:
    exe = fps_auto_ab.build("HEAD", tmp_path)
    series = fps_auto_ab.cases()
    assert fps_auto_ab.replay(exe, series["hitch"]) == (0.0, 2)
    assert fps_auto_ab.replay(exe, series["steady 35"])[1] == 3
    assert fps_auto_ab.replay(exe, series["steady 80"])[1] == 4


def test_flat_replaces_only_held_frames(tmp_path: Path) -> None:
    cap = tmp_path / "c.json"
    ms = [22.0, 50.0, 50.1, 71.0, 50.0, 22.0]
    cap.write_text(json.dumps({"Runs": [{"CaptureData": {"MsBetweenPresents": ms}}]}), encoding="utf-8-sig")
    assert fps_auto_ab.capfx(cap, "1:5=22") == [22.0, 22.0, 22.0, 71.0, 22.0, 22.0]
