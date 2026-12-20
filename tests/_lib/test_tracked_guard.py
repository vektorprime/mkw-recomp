"""tracked_guard.py, the plugin every run loads: a run whose test changed a tracked file fails and names it, and a
run that writes only under tmp_path passes (09/12/2026: a fixture emptied docs/project/performance.tsv).

Usage: uv run pytest tests/_lib/test_tracked_guard.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

pytest_plugins = ["pytester"]
LIB = str(Path(__file__).resolve().parent)


def _repo(pytester, monkeypatch) -> None:
    monkeypatch.setenv("PYTHONPATH", LIB + os.pathsep + os.environ.get("PYTHONPATH", ""))
    root = pytester.path
    (root / "data.tsv").write_text("a\n")
    for cmd in (
        ["init", "-q"],
        ["add", "data.tsv"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", *cmd], cwd=root, check=True)


def test_a_test_that_changes_a_tracked_file_fails_the_run(pytester, monkeypatch) -> None:
    _repo(pytester, monkeypatch)
    pytester.makepyfile(test_w='from pathlib import Path\ndef test_w():\n    Path("data.tsv").write_text("b\\n")\n')
    r = pytester.runpytest_subprocess("-p", "tracked_guard", "-p", "no:cacheprovider", "-n", "0")
    assert r.ret == 1
    r.stdout.fnmatch_lines(["*tests changed tracked files*data.tsv*"])


def test_writing_under_tmp_path_passes(pytester, monkeypatch) -> None:
    _repo(pytester, monkeypatch)
    pytester.makepyfile(test_w="def test_w(tmp_path):\n    (tmp_path / 'x').write_text('y')\n")
    assert pytester.runpytest_subprocess("-p", "tracked_guard", "-p", "no:cacheprovider", "-n", "0").ret == 0
