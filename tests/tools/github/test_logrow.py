"""tools/github/logrow.py: a player's mkw.log as one row of fixed fields.

The race speed counts only the 5 s windows between `race: in a race` and `race: out of the race`, the frame times come
from the exit line, and the OS from where the log lives (09/12/2026: the performance table was 20 rows copied by hand
and RecompLauncher's reviews bring hundreds of logs).

Usage: uv run pytest tests/tools/github/test_logrow.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

SOURCE = Path(__file__).resolve().parents[3] / "tools/github/logrow.py"
sys.path.insert(0, str(SOURCE.parent))
_spec = importlib.util.spec_from_file_location("logrow_under_test", SOURCE)
assert _spec and _spec.loader
logrow = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(logrow)

LOG = r"""[host] log: C:\Recomp Library\mkw-recomp\recompdata/logs/mkw.log (MKW Recomp 0.1.23)
[host] vk: using gpu 0: NVIDIA GeForce RTX 3060
[host] vk: heap 1 limited to 11978 MiB: budget 12278 MiB less MKW_VRAM_MARGIN (MKW_GPU_MEM_LIMIT=0 lifts it)
[host] resolution: 1080 lines (3D 1080, screen 1080, docked), detail distance 0: 12 fields in x
[host] temporal: DLSS (MKW_TEMPORAL dlss, quality quality, 3D at 667/1000 of the output)
[host] game: speed 0.90x over 5.0 s (270 frames, 0 interval changes, MKW_FPS 60)
[host] race: in a race at the start of IsSequenceFlag
[host] race: split screen with 2 player views (shadow-map runs, 60 frames in a row)
[host] game: speed 0.80x over 5.0 s (240 frames, 0 interval changes, MKW_FPS 60)
[host] game: speed 0.60x over 10.0 s (360 frames, 0 interval changes, MKW_FPS 60)
[host] race: out of the race at the start of ChatUIReady
[host] game: speed 1.00x over 5.0 s (300 frames, 0 interval changes, MKW_FPS 60)
[host] frametime: exit: 1040 frames in 17.6 s, mean 59.0 fps, 1% low 33.3 fps, over 25 ms 16, 50 ms 6, 100 ms 0
"""


def test_row_reads_machine_settings_and_race_speed():
    r = logrow.row(LOG)
    assert (r["version"], r["os"], r["gpu"], r["vram_mib"]) == ("0.1.23", "windows", "NVIDIA GeForce RTX 3060", "12278")
    assert (r["lines"], r["lines_3d"], r["temporal"], r["views"]) == ("1080", "1080", "dlss", "2")
    # race: (0.80*5 + 0.60*10) / 15; the menus before and after it apart
    assert (r["race_s"], r["race_speed"], r["menu_speed"]) == ("15", "0.67", "0.95")
    assert r["session_speed"] == "0.78"  # (0.9*5 + 0.8*5 + 0.6*10 + 1.0*5) / 25
    assert (r["fps_mean"], r["fps_low1"], r["over_25ms"], r["over_50ms"], r["exit_s"]) == (
        "59.0",
        "33.3",
        "16",
        "6",
        "17.6",
    )
    assert r["error"] == ""


def test_row_takes_the_first_fatal_and_the_os_from_the_path():
    r = logrow.row(
        "[host] log: /home/deck/Games/mkw.log (MKW Recomp 0.1.22)\n[host] FATAL: vk: device lost\n[host] FATAL: other\n"
    )
    assert (r["os"], r["error"]) == ("steamdeck", "FATAL: vk: device lost")
    assert logrow.os_of("/home/ana/mkw.log") == "linux"
