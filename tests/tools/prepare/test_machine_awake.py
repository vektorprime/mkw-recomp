"""The system kept awake while the setup runs, the screen left free to sleep (tools/prepare/machine.py hold_awake):
Windows asks for ES_CONTINUOUS | ES_SYSTEM_REQUIRED without ES_DISPLAY_REQUIRED, Linux holds a systemd-inhibit sleep
lock for as long as prepare.py lives and goes on without one when systemd-inhibit is missing. Why: the start screen kept
the display on for the whole setup (about an hour, 0.1.23, Windows), which also kept the PC from sleeping; once the
screen may sleep, the system must not.

Usage: uv run pytest tests/tools/prepare/test_machine_awake.py
"""

import ctypes
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/prepare"))
import machine

PREPARE = Path(__file__).resolve().parents[3] / "tools/prepare/prepare.py"
ES_DISPLAY_REQUIRED = 0x2


def test_windows_holds_the_system_and_not_the_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    flags: list[int] = []
    k32 = types.SimpleNamespace(SetThreadExecutionState=lambda f: flags.append(f) or 0x80000000)
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: k32, raising=False)
    machine.hold_awake()
    assert flags == [0x80000001]
    assert not flags[0] & ES_DISPLAY_REQUIRED


def test_linux_holds_a_sleep_lock_until_the_setup_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/systemd-inhibit" if name == "systemd-inhibit" else None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    machine.hold_awake()
    assert len(started) == 1
    cmd = started[0]
    assert cmd[0] == "/usr/bin/systemd-inhibit"
    assert "--what=sleep" in cmd and "--mode=block" in cmd
    assert cmd[cmd.index("tail") :] == ["tail", f"--pid={os.getpid()}", "-f", "/dev/null"]


def test_without_systemd_inhibit_the_setup_goes_on(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    machine.hold_awake()
    assert started == []
    assert "no systemd-inhibit" in capsys.readouterr().err


def test_the_setup_holds_it_once_its_tools_are_its_own() -> None:
    assert "    own_children()\n    hold_awake()\n" in PREPARE.read_text(encoding="utf-8")
