"""A pytest plugin for every run (`-p tracked_guard` in pyproject.toml): no test may change a file git tracks; the run
fails naming it.

Why: on 09/12/2026 a fixture of test_perf_runs.py set the module's DATA path after import, but `load(path=DATA)` had
bound the real docs/project/performance.tsv as its default, so the pre-commit's tests emptied the data file and
nobody saw it until cog reported a stale summary. A test writes under tmp_path; a module constant a test points
elsewhere is read when called, never as an argument's default.

Only the controlling process checks (pytest-xdist's workers share the tree): it snapshots the tracked files that differ
from HEAD (and their content) when the run starts and compares at the end.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest


def _changed(root: Path) -> dict[str, str]:
    """Tracked files of the run's root that differ from HEAD, each with a hash of its content ('' when deleted)."""
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no", "-z"], cwd=root, capture_output=True, text=True
    )
    if out.returncode:
        return {}
    files = {}
    for entry in out.stdout.split("\0"):
        if len(entry) < 4:
            continue
        path = entry[3:]
        p = root / path
        files[path] = hashlib.sha1(p.read_bytes()).hexdigest() if p.is_file() else ""
    return files


def _controller(config: pytest.Config) -> bool:
    return not hasattr(config, "workerinput")


def pytest_sessionstart(session: pytest.Session) -> None:
    if _controller(session.config):
        session.config.stash[_KEY] = _changed(session.config.rootpath)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if not _controller(session.config) or _KEY not in session.config.stash:
        return
    before, after = session.config.stash[_KEY], _changed(session.config.rootpath)
    touched = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    if touched:
        rep = session.config.pluginmanager.get_plugin("terminalreporter")
        msg = "tests changed tracked files (a test writes under tmp_path only): " + ", ".join(touched)
        if rep:
            rep.write_line(msg, red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


_KEY = pytest.StashKey[dict[str, str]]()
