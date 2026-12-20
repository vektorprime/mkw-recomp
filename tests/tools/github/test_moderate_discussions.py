"""What the Discussions bot (tools/github/moderate_discussions.py on_discussion) writes, with a GitHub stand-in that
records each write instead of running it:

- a post read as a bug report gets the issue forms and stays open for a person, its reply without the reopen note
  (7970dfce, #944 and #563: measurements of a port and a feature request were closed as bugs).
- a question for the game is answered and closed; a post a maintainer already answered, a closed one and one outside
  the moderated categories get nothing.

The reading of gh's JSON as UTF-8 (f875986e, #758) is in test_moderate_encoding.py.

Usage: uv run pytest tests/tools/github/test_moderate_discussions.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/github/moderate_discussions.py"


@pytest.fixture
def mod(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "tools/github"))  # its helpers, also for a copy of it elsewhere
    spec = importlib.util.spec_from_file_location("moderate_discussions_under_test", SOURCE)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, m)
    spec.loader.exec_module(m)
    return m


def writes(mod: types.ModuleType, d: dict) -> list[tuple[str, dict]]:
    """The GraphQL writes on_discussion makes for d: (mutation, variables)."""
    done: list[tuple[str, dict]] = []
    gh = mod.GitHub("o/r", apply=True)
    gh.query = lambda q, **v: done.append(("close" if q == mod.CLOSE else "comment", v)) or {}
    mod.on_discussion(gh, d, set(), [], [])
    return done


def discussion(title: str, body: str, category: str = "Q&A", closed: bool = False, comments: list | None = None) -> dict:
    return {
        "id": "D_1", "number": 7, "title": title, "body": body, "closed": closed, "category": {"name": category},
        "authorAssociation": "NONE", "comments": {"nodes": comments or []},
    }  # fmt: skip


CRASH = ("Game crashes after the intro", "It closes with an error every time I start a race. Windows 11, RTX 3060.")


def test_a_bug_report_gets_the_forms_and_stays_open(mod: types.ModuleType) -> None:
    done = writes(mod, discussion(*CRASH))
    assert [w for w, _ in done] == ["comment"]  # 7970dfce, #944
    body = done[0][1]["body"]
    assert "issues/new?template=bug_report.yml" in body and mod.TEXT["reopen"].strip() not in body


def test_a_question_for_the_game_is_answered_and_closed(mod: types.ModuleType) -> None:
    done = writes(mod, discussion("Where do I get prod.keys?", "The setup asks for them."))
    assert [w for w, _ in done] == ["comment", "close"]


@pytest.mark.parametrize(
    "d",
    [
        discussion(*CRASH, closed=True),
        discussion(*CRASH, category="Announcements"),
        discussion(*CRASH, comments=[{"authorAssociation": "OWNER", "body": "Looking", "createdAt": "1",
                                      "replies": {"nodes": []}}]),  # fmt: skip
    ],
)
def test_nothing_is_written(mod: types.ModuleType, d: dict) -> None:
    assert writes(mod, d) == []


def comment_writes(mod: types.ModuleType, d: dict) -> list[tuple[str, dict]]:
    """The GraphQL writes on_comment makes for d."""
    done: list[tuple[str, dict]] = []
    gh = mod.GitHub("o/r", apply=True)
    gh.query = lambda q, **v: done.append(("close" if q == mod.CLOSE else "reopen", v)) or {}
    mod.on_comment(gh, d)
    return done


def ours(body: str) -> dict:
    return {"authorAssociation": "OWNER", "body": body, "createdAt": "2", "author": {"login": "maint"},
            "replies": {"nodes": []}}  # fmt: skip


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        # 10/12/2026: #1203 and the discussions answered with a fix were closed by hand in the same step
        ("Done: it is in `main` and comes in the next release.", "RESOLVED"),
        ("Fixed in v0.1.20: update and it shows.", "RESOLVED"),
        ("Online play is not part of this project; MKWMP has its own.", "RESOLVED"),
        ("This is the same as #113, we follow it there.", "DUPLICATE"),
    ],
)
def test_a_maintainer_reply_that_settles_it_closes_it(mod: types.ModuleType, reply: str, why: str) -> None:
    assert comment_writes(mod, discussion(*CRASH, comments=[ours(reply)])) == [("close", {"id": "D_1", "why": why})]


def test_a_maintainer_question_leaves_it_open(mod: types.ModuleType) -> None:
    assert comment_writes(mod, discussion(*CRASH, comments=[ours("Which course and spot is it?")])) == []
