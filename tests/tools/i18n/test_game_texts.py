"""The game texts' check against the player's copy (tools/i18n/game_texts.py build, mismatched), with the copy's labels
and the translation stood in and no archives to rewrite:

- the setup (not strict) leaves in the base language the texts that do not match the player's version, labels gone or
  retagged, and builds the rest (f687a327: 81 labels of the 1.0.0 Catalan, Galician and Basque texts stopped every
  1.8.0 setup at its last step).
- the build command (strict) stops on a changed tag, but not on a label of another version.
- mismatched names the labels the copy lacks and those whose tags differ, in order.
- the ._ file macOS writes beside each archive it copies (AppleDouble, the archive's name but not its data) is
  not read as an archive (#1199).

Usage: uv run pytest tests/tools/i18n/test_game_texts.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/i18n/game_texts.py"

COPY = {  # the player's copy (Spanish): a label 1.8.0 retagged and one it dropped are not here as the translation has them
    "Menu/Top/Title": "Carrera",
    "Menu/Top/Count": "{0E 0001 0002} vueltas",
    "Menu/Top/Retag": "{0E 0003 0004} puntos",
}
TRANSLATION = {  # Catalan, made on 1.0.0
    "Menu/Top/Title": "Cursa",
    "Menu/Top/Count": "{0E 0001 0002} voltes",
    "Menu/Top/Retag": "{0E 0001 0002} punts",  # 1.0.0's tag
    "Menu/Top/Gone": "Desapareguda",  # not in 1.8.0
}


def load(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "tools/i18n"))  # its helpers, also for a copy of it elsewhere
    fonts = types.ModuleType("game_fonts")
    setattr(fonts, "build", lambda *_: [])  # noqa: B010 - a module made here
    monkeypatch.setitem(sys.modules, "game_fonts", fonts)
    spec = importlib.util.spec_from_file_location("game_texts_under_test", SOURCE)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def gt(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    m = load(monkeypatch)
    monkeypatch.setattr(m, "folder_lines", lambda *_, **__: list(COPY.items()))
    monkeypatch.setattr(m, "read_translation", lambda *_: dict(TRANSLATION))
    return m


def test_mismatched_names_gone_and_retagged_labels(gt: types.ModuleType) -> None:
    assert sorted(gt.mismatched(COPY, TRANSLATION)) == ["Menu/Top/Gone", "Menu/Top/Retag"]


def test_the_setup_leaves_the_mismatched_texts_in_the_base_language(
    gt: types.ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gt.build("ca", tmp_path / "out", romfs=tmp_path, strict=False)  # f687a327
    err = capsys.readouterr().err
    assert "ca: 2 of 4 texts do not match this copy of the game, left in EUes" in err
    assert "ca: 2 of 3 texts translated" in err
    assert (tmp_path / "out/manifest.tsv").is_file()


def test_the_build_command_stops_on_a_changed_tag(gt: types.ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="Menu/Top/Retag"):
        gt.build("ca", tmp_path / "out", romfs=tmp_path, strict=True)


def test_the_build_command_takes_a_label_of_another_version(
    gt: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    same_tags = {k: v for k, v in TRANSLATION.items() if "Retag" not in k}
    monkeypatch.setattr(gt, "read_translation", lambda *_: same_tags)
    gt.build("ca", tmp_path / "out", romfs=tmp_path, strict=True)
    assert (tmp_path / "out/manifest.tsv").is_file()


# an empty little-endian SARC (header, SFAT and SFNT with no files) and the start of an AppleDouble file
EMPTY_SARC = (b"SARC" + struct.pack("<H", 0x14) + b"\xff\xfe" + struct.pack("<IIHH", 0x28, 0x28, 0x100, 0)
              + b"SFAT" + struct.pack("<HHI", 0xC, 0, 0x65) + b"SFNT" + struct.pack("<HH", 8, 0))  # fmt: skip
APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        " + bytes(214)


def test_dot_files_beside_the_archives_are_not_read(
    gt: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Mals/EUes"
    folder.mkdir(parents=True)
    (folder / "MsgMain.msarc").write_bytes(EMPTY_SARC)
    (folder / "._MsgMain.msarc").write_bytes(APPLEDOUBLE)
    gt.build("ca", tmp_path / "out", romfs=tmp_path, strict=False)  # the rewrite's own scan of the folder
    monkeypatch.undo()  # the real folder_lines, which the setup's last step stopped in
    m = load(monkeypatch)
    assert m.folder_lines(folder) == []
    assert m.archives(folder) == [folder / "MsgMain.msarc"]
