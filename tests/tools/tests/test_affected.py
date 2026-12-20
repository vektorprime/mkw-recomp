"""tools/tests/affected.py runs the tests without the variables git exports to a hook (GIT_DIR, GIT_INDEX_FILE...).

Why: a pre-commit made from a linked worktree carries GIT_DIR and GIT_INDEX_FILE, and a test that makes a scratch
repository (tests/tools/git/test_mover_encoding.py: git init, add -A, commit -m x in a temporary folder) then wrote
into the repository being committed to: a commit "x" of the test's files on the branch, the index replaced by them and
core.bare = true in its config (08/12/2026, a commit of README.md from build/pr-fsr4). Here a scratch repository stands
for the one being committed to.

Usage: uv run pytest tests/tools/tests/test_affected.py
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/tests/affected.py"
WHO = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture(scope="module")
def affected() -> ModuleType:
    spec = importlib.util.spec_from_file_location("affected", SOURCE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def outside(affected: ModuleType) -> dict[str, str]:
    """This process's environment as outside any hook: the test itself may run under one."""
    return {**affected.without_git_location(dict(os.environ)), **WHO}


def git(cwd: Path, env: dict[str, str], *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def test_the_location_variables_go_and_the_rest_stays(affected: ModuleType) -> None:
    env = {
        "GIT_DIR": "/repo/.git/worktrees/w",
        "GIT_INDEX_FILE": "/repo/.git/worktrees/w/index",
        "GIT_WORK_TREE": "/repo/w",
        "GIT_COMMON_DIR": "/repo/.git",
        "GIT_PREFIX": "sub/",
        "GIT_OBJECT_DIRECTORY": "/repo/.git/objects",
        "GIT_AUTHOR_NAME": "someone",  # who commits is not where: a test's own commits may rely on it
        "GIT_EDITOR": "true",
        "PATH": "/usr/bin",
        "SRCCUT_CC": "gcc",
    }
    assert affected.without_git_location(env) == {
        "GIT_AUTHOR_NAME": "someone",
        "GIT_EDITOR": "true",
        "PATH": "/usr/bin",
        "SRCCUT_CC": "gcc",
    }
    assert env["GIT_DIR"] == "/repo/.git/worktrees/w"  # the caller's own is not changed


def test_a_tests_scratch_repository_leaves_the_one_committed_to_alone(affected: ModuleType, tmp_path: Path) -> None:
    clean = outside(affected)
    real, scratch = tmp_path / "real", tmp_path / "scratch"
    real.mkdir()
    scratch.mkdir()
    (real / "kept.txt").write_text("kept\n", encoding="utf-8")
    git(real, clean, "init", "-q")
    git(real, clean, "add", "-A")
    git(real, clean, "commit", "-q", "-m", "the project")
    head = git(real, clean, "rev-parse", "HEAD")
    # what git gives a pre-commit hook started in a linked worktree
    hook = {**clean, "GIT_DIR": str(real / ".git"), "GIT_INDEX_FILE": str(real / ".git/index")}
    child = {**affected.without_git_location(hook), **WHO}
    (scratch / "fixture.txt").write_text("a test's own file\n", encoding="utf-8")
    git(scratch, child, "init", "-q")  # as test_mover_encoding.py does in its temporary folder
    git(scratch, child, "add", "-A")
    git(scratch, child, "commit", "-q", "-m", "x")
    assert git(real, clean, "rev-parse", "HEAD") == head
    assert git(real, clean, "log", "--format=%s") == "the project"
    assert git(real, clean, "config", "--get", "core.bare") == "false"
    assert git(real, clean, "status", "--short") == ""
    assert git(scratch, clean, "log", "--format=%s") == "x"  # the scratch repository is its own


def test_both_pytest_runs_get_that_environment() -> None:
    # the first run and the gcc pass: neither hands the hook's environment on as it is
    text = SOURCE.read_text(encoding="utf-8")
    runs = [ln for ln in text.splitlines() if '"pytest"' in ln and "subprocess.run" in ln]
    assert len(runs) == 2
    assert all("env=" in ln for ln in runs)
    assert text.count("without_git_location(") >= 3  # its definition and one use for each run
