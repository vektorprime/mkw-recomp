"""Back up a player's saves, or import a save made elsewhere (an emulator, a console backup tool) over them.

backup: the profile folder as one zip in the game folder's backups/, named after the player and the time. The start
screen's Tools page runs it (ui/launcher/launcher_tools.cpp) so a save survives a broken update or a deleted folder;
the zip opens with any archiver and goes back by unpacking it over the profile folder.

import (discussion #984): the folder holding the game's save files (the one with Play/ inside, as Ryujinx, Eden or
JKSV keep it; a folder above it is searched) becomes the player's committed save, <profile>/save/<uid>/ (fs_host.c),
after a backup of the profile as above. The uid is the player's account.uid (ov_system.c load_uid: 16 bytes, lo then
hi); without one, the newest save's, else a new one. Finished commits not swapped in yet (save-tx/ready-<n>, new)
would replace the import at the next start, so they go too; the game must not be running.

Prints one line for the start screen: "done <zip>" (backup; import: the backup made first, "-" when there was no save
yet, after a line "imported <folder>"), or "error <code> <detail>" (code: noprofile, nosave, same, io).

Usage: python tools/prepare/saves.py backup --profile <player folder> --dest <game>/backups --name <player name>
       python tools/prepare/saves.py import --source <folder> --profile <player folder> --dest <game>/backups
              --name <player name>
"""

import argparse
import os
import re
import shutil
import stat
import sys
import time
import zipfile
from pathlib import Path

UID_DIR = re.compile(r"^[0-9a-f]{32}$")
SEARCH_DEPTH = 6  # Eden: nand/user/save/0000000000000000/<user>/<title>/Play


class Refused(Exception):
    """A refused import: args are (code, detail)."""


def raise_scan_error(error: OSError) -> None:
    raise error


def backup(profile: Path, dest: Path, name: str) -> str:
    if not profile.is_dir():
        raise FileNotFoundError(f"noprofile {profile}")
    dest.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "_", name).strip("._") or "player"
    stem = f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}"
    number = 0
    while True:
        out = dest / f"{stem}{f'-{number}' if number else ''}.zip"
        number += 1
        if out.exists():
            continue
        tmp = out.with_suffix(".part")
        try:
            stream = tmp.open("xb")  # reserve the name across processes; stale partials stay untouched
        except FileExistsError:
            continue
        # Another backup may have published after our exists() but before we reserved its old partial name.
        if out.exists():
            stream.close()
            tmp.unlink()
            continue
        try:
            with stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
                # Skipping an unreadable directory would publish a ZIP with missing saves.
                for folder, dirs, files in profile.walk(on_error=raise_scan_error):
                    for entry in dirs + files:
                        path = folder / entry
                        if (path.is_symlink() or path.is_junction()) and path.is_dir():
                            raise OSError(f"cannot back up linked directory: {path}")
                    dirs.sort()
                    for filename in sorted(files):
                        path = folder / filename
                        try:
                            mode = path.stat().st_mode
                        except FileNotFoundError:
                            if path.is_symlink():
                                continue  # a dangling link has no file contents to back up
                            raise
                        if stat.S_ISREG(mode):
                            z.write(path, path.relative_to(profile))
            tmp.replace(out)  # a backup is whole or absent, never half written
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return str(out)


def save_roots(source: Path) -> list[Path]:
    """The folders under source (itself included, SEARCH_DEPTH down) that hold a Play folder with .sav files."""
    if source.name == "Play" and source.is_dir():
        source = source.parent
    found = []
    for folder, dirs, _ in source.walk():
        if len(folder.relative_to(source).parts) >= SEARCH_DEPTH:
            dirs.clear()
        play = folder / "Play"
        if play.is_dir() and any(p.suffix == ".sav" for p in play.iterdir() if p.is_file()):
            found.append(folder)
            dirs.clear()  # the save's own folders hold no other save
    return found


def newest(root: Path) -> float:
    return max((p.stat().st_mtime for p in (root / "Play").iterdir() if p.is_file()), default=0.0)


def player_uid(profile: Path) -> str:
    """The save folder's name for the player: account.uid, else the newest save's, else a new uid kept in account.uid."""
    uid_file = profile / "account.uid"
    data = uid_file.read_bytes() if uid_file.is_file() else b""
    if len(data) == 16 and any(data):
        lo, hi = int.from_bytes(data[:8], "little"), int.from_bytes(data[8:], "little")
        return f"{hi:016x}{lo:016x}"
    saves = profile / "save"
    named = [p for p in saves.iterdir() if p.is_dir() and UID_DIR.match(p.name)] if saves.is_dir() else []
    if named:
        name = max(named, key=lambda p: p.stat().st_mtime).name
    else:
        name = os.urandom(16).hex()
    hi, lo = int(name[:16], 16), int(name[16:], 16)
    tmp = uid_file.with_suffix(".tmp")
    tmp.write_bytes(lo.to_bytes(8, "little") + hi.to_bytes(8, "little"))
    tmp.replace(uid_file)
    return name


def import_save(source: Path, profile: Path, dest: Path, name: str) -> tuple[str, Path]:
    """Copies the save found in source over the player's; returns the backup zip ("-": nothing to back up) and the
    folder imported."""
    if not source.is_dir():
        raise Refused("nosave", str(source))
    roots = save_roots(source)
    if not roots:
        raise Refused("nosave", str(source))
    root = max(roots, key=newest)  # Ryujinx keeps the commit before in a sibling folder: the newest is the save
    profile.mkdir(parents=True, exist_ok=True)
    uid = player_uid(profile)
    save = profile / "save" / uid
    if root.resolve().is_relative_to(profile.resolve()):  # the player's own save or one of its backups
        raise Refused("same", str(root))
    zip_name = backup(profile, dest, name) if save.is_dir() else "-"
    stage, old = save.with_name(uid + ".import"), save.with_name(uid + ".replaced")
    for leftover in (stage, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    shutil.copytree(root, stage, symlinks=False)
    if save.exists():
        save.rename(old)
    stage.rename(save)
    if old.exists():
        shutil.rmtree(old)
    tx = profile / "save-tx"
    if tx.is_dir():
        for p in tx.iterdir():
            if p.is_dir() and (p.name == "new" or p.name.startswith("ready-")):
                shutil.rmtree(p)
    return zip_name, root


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # the launcher reads this pipe as UTF-8
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--profile", type=Path, required=True)
    b.add_argument("--dest", type=Path, required=True)
    b.add_argument("--name", default="player")
    i = sub.add_parser("import")
    i.add_argument("--source", type=Path, required=True)
    i.add_argument("--profile", type=Path, required=True)
    i.add_argument("--dest", type=Path, required=True)
    i.add_argument("--name", default="player")
    args = ap.parse_args()
    if args.cmd == "import":
        try:
            zip_name, root = import_save(args.source, args.profile, args.dest, args.name)
            print("imported", root, flush=True)
            print("done", zip_name, flush=True)
        except Refused as e:
            print("error", *e.args, flush=True)
            sys.exit(1)
        except OSError as e:
            print("error io", e, flush=True)
            sys.exit(1)
        return
    try:
        print("done", backup(args.profile, args.dest, args.name), flush=True)
    except FileNotFoundError as e:
        print("error", e.args[0] if str(e.args[0]).startswith("noprofile") else f"io {e}", flush=True)
        sys.exit(1)
    except OSError as e:
        print("error io", e, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
