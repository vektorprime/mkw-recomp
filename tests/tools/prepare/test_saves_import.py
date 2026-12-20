"""Importing a save made elsewhere puts it where the game loads it, after a backup, and nothing at the next start
overrides it.

Why: discussion #984 asked to use a save from an emulator. fs_host.c loads <profile>/save/<uid>/ named after
account.uid (ov_system.c load_uid), and a finished commit left in save-tx/ready-<n> rolls forward over it at start.
Exercise saves.import_save and its CLI on invented emulator layouts and profiles, without a launcher or game.
Usage: uv run pytest tests/tools/prepare/test_saves_import.py
"""

import importlib.util
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/prepare/saves.py"
spec = importlib.util.spec_from_file_location("save_import", SCRIPT)
saves = importlib.util.module_from_spec(spec)
spec.loader.exec_module(saves)

LO, HI = 0x0123456789ABCDEF, 0x1111222233334444
UID = f"{HI:016x}{LO:016x}"


def emulator_save(base: Path, marker: bytes) -> Path:
    """An Eden-like tree: nand/user/save/0000000000000000/<user>/<title>/Play/*.sav."""
    root = base / "nand/user/save/0000000000000000/AABBCCDD/0100000000000001"
    (root / "Play").mkdir(parents=True)
    (root / "Play/account.sav").write_bytes(marker)
    (root / "Play/ghost_list.sav").write_bytes(b"ghosts")
    return root


@pytest.fixture
def profile(tmp_path):
    p = tmp_path / "profile"
    (p / f"save/{UID}/Play").mkdir(parents=True)
    (p / f"save/{UID}/Play/account.sav").write_bytes(b"old")
    (p / "account.uid").write_bytes(LO.to_bytes(8, "little") + HI.to_bytes(8, "little"))
    return p


def test_import_replaces_the_players_save_after_a_backup(tmp_path, profile):
    emulator_save(tmp_path / "eden", b"imported")
    (profile / "save-tx/ready-3/Play").mkdir(parents=True)  # a finished commit that would roll forward at start
    (profile / "save-tx/new").mkdir()
    zip_name, root = saves.import_save(tmp_path / "eden", profile, tmp_path / "backups", "Player")
    assert root.name == "0100000000000001"
    assert (profile / f"save/{UID}/Play/account.sav").read_bytes() == b"imported"
    assert (profile / f"save/{UID}/Play/ghost_list.sav").read_bytes() == b"ghosts"
    assert not (profile / "save-tx/ready-3").exists() and not (profile / "save-tx/new").exists()
    assert sorted(p.name for p in (profile / "save").iterdir()) == [UID]
    with zipfile.ZipFile(zip_name) as z:
        assert z.read(f"save/{UID}/Play/account.sav") == b"old"


def test_the_play_folder_itself_and_the_newest_of_two_commits(tmp_path, profile):
    ryu = tmp_path / "ryujinx/bis/user/save/0000000000000001"
    for sub, marker in (("1", b"older"), ("0", b"newer")):
        (ryu / sub / "Play").mkdir(parents=True)
        (ryu / sub / "Play/account.sav").write_bytes(marker)
    os.utime(ryu / "1/Play/account.sav", (1_000_000, 1_000_000))
    saves.import_save(ryu, profile, tmp_path / "backups", "Player")
    assert (profile / f"save/{UID}/Play/account.sav").read_bytes() == b"newer"
    saves.import_save(ryu / "1/Play", profile, tmp_path / "backups", "Player")
    assert (profile / f"save/{UID}/Play/account.sav").read_bytes() == b"older"


def test_a_player_without_account_or_save_gets_one_the_game_reads(tmp_path):
    emulator_save(tmp_path / "eden", b"imported")
    profile = tmp_path / "new"
    zip_name, _ = saves.import_save(tmp_path / "eden", profile, tmp_path / "backups", "Player")
    assert zip_name == "-"
    data = (profile / "account.uid").read_bytes()
    assert len(data) == 16
    lo, hi = int.from_bytes(data[:8], "little"), int.from_bytes(data[8:], "little")
    assert (profile / f"save/{hi:016x}{lo:016x}/Play/account.sav").read_bytes() == b"imported"


def test_refused_without_a_save_or_with_the_players_own(tmp_path, profile):
    (tmp_path / "empty/Play").mkdir(parents=True)  # a Play folder without .sav files is not a save
    with pytest.raises(saves.Refused) as e:
        saves.import_save(tmp_path / "empty", profile, tmp_path / "backups", "Player")
    assert e.value.args[0] == "nosave"
    with pytest.raises(saves.Refused) as e:
        saves.import_save(profile / f"save/{UID}", profile, tmp_path / "backups", "Player")
    assert e.value.args[0] == "same"
    assert (profile / f"save/{UID}/Play/account.sav").read_bytes() == b"old"
    assert not (tmp_path / "backups").exists()


def test_cli_last_line_is_the_launchers_protocol(tmp_path, profile):
    emulator_save(tmp_path / "eden", b"imported")
    base = [sys.executable, "-I", str(SCRIPT), "import", "--profile", str(profile), "--dest", str(tmp_path / "b")]
    ok = subprocess.run([*base, "--source", str(tmp_path / "eden")], capture_output=True, text=True, check=True)
    assert ok.stdout.splitlines()[-1].startswith("done ") and ok.stdout.splitlines()[-1].endswith(".zip")
    bad = subprocess.run([*base, "--source", str(tmp_path / "nowhere")], capture_output=True, text=True)
    assert bad.returncode == 1
    assert bad.stdout.splitlines()[-1] == f"error nosave {tmp_path / 'nowhere'}"
