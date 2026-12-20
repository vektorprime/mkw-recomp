"""Add the game to Steam as a non-Steam game, for Big Picture and the Steam Deck: an entry in every Steam user's
config/shortcuts.vdf (Steam's binary key-value format), the one Steam's own "Add a Non-Steam Game" writes. An entry with
the same executable is replaced, not doubled. Steam reads the file when it starts and writes its own list over it while
it runs, so with Steam running nothing is written and the player is asked to close it. The start screen's Tools page
runs it (ui/launcher/launcher_tools.cpp).

The format, from Steam's files themselves: a map is 0x00 <name> NUL <entries> 0x08, a string 0x01 <name> NUL <value>
NUL, a 32-bit integer 0x02 <name> NUL <4 bytes LE>, a 64-bit one 0x07 <name> NUL <8 bytes LE>. The appid Steam derives
for a shortcut is crc32(exe + name) with the top bit set.

Steam's Gaming Mode (a Steam Deck, Bazzite) shows a non-Steam game by its library images, a grey tile without them, and
its icon from the "icon" field, which Steam cannot take from a Linux executable (the AppImage). So each user's
config/grid/ gets the port's own images, drawn by tools/build/icon.py (the chequered flag on a blue rounded square, no
art of the game) on the start screen's dark tones: the portrait capsule <appid>p.png (600x900), the wide one
<appid>.png (920x430), the hero <appid>_hero.png (1920x620), the logo <appid>_logo.png and the icon <appid>_icon.png,
which "icon" names. With --art, the start screen's own drawing of them in its look (launcher.cpp steam_art_draw:
the waving chequered flag or the player's splash.png, the logo, the title) instead. An image already there is kept
unless it is the one this script wrote last (<appid>_mkw-recomp.txt): the player's own (SteamGridDB's) stays.

Prints one line for the start screen: "done <updated> [<skipped>]", or "error <code> <detail>" (nosteam, running, io)
if no shortcut was added. The skipped count is present when some profiles could not be updated.

Usage: python tools/prepare/steam.py add --name "Mario Kart World" --exe <program> --dir <its folder> [--art DIR]
"""

import argparse
import hashlib
import os
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import icon  # noqa: E402  (tools/build/icon.py: the port's logo)

TOP, BOTTOM = (30, 35, 46), (15, 17, 24)  # the start screen's dark blue-grey, lighter at the top
LOGO = 320  # pixels of the logo drawn once and placed on every image


def steam_dir() -> Path | None:
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            return None
    home = Path.home()
    for d in (
        home / ".steam/steam",
        home / ".local/share/Steam",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ):
        if (d / "userdata").is_dir():
            return d
    return None


def steam_running(steam: Path) -> bool:
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as k:
                pid = int(winreg.QueryValueEx(k, "pid")[0])
        except OSError, ValueError:
            return False
        return pid != 0 and windows_process_alive(pid)
    pid = steam.parent / "steam.pid" if steam.name == "steam" else Path.home() / ".steam/steam.pid"
    try:
        os.kill(int(pid.read_text().strip()), 0)
        return True
    except OSError, ValueError:
        return False


def windows_process_alive(pid: int) -> bool:
    """Whether process pid still runs: Steam leaves its last pid in the registry when it does not close cleanly."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: there, but not ours to open
    try:
        code = ctypes.c_ulong()
        alive = kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        return bool(alive) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def read_map(b: bytes, i: int) -> tuple[dict, int]:
    out: dict = {}
    while b[i] != 0x08:
        t, i = b[i], i + 1
        end = b.index(0, i)
        key, i = b[i:end].decode("utf-8"), end + 1
        if t == 0x00:
            out[key], i = read_map(b, i)
        elif t == 0x01:
            end = b.index(0, i)
            out[key], i = b[i:end].decode("utf-8"), end + 1
        elif t == 0x02:
            out[key], i = struct.unpack_from("<i", b, i)[0], i + 4
        elif t == 0x07:
            out[key], i = ("u64", struct.unpack_from("<Q", b, i)[0]), i + 8
        else:
            raise ValueError(f"unknown type {t} at {i}")
    return out, i + 1


def write_map(m: dict) -> bytes:
    out = bytearray()
    for k, v in m.items():
        name = k.encode() + b"\0"
        if isinstance(v, dict):
            out += b"\x00" + name + write_map(v)
        elif isinstance(v, tuple):
            out += b"\x07" + name + struct.pack("<Q", v[1])
        elif isinstance(v, int):
            out += b"\x02" + name + struct.pack("<i", v)
        else:
            out += b"\x01" + name + str(v).encode() + b"\0"
    return bytes(out + b"\x08")


def png(w: int, h: int, rows: bytes, alpha: bool) -> bytes:
    """A PNG of rows that each start with filter byte 0, RGB or RGBA."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def tile(w: int, h: int, logo: bytes | None) -> bytes:
    """An opaque w x h image: the dark gradient, the logo (icon.render rows, LOGO wide) blended in at the centre."""
    out = bytearray()
    x0, y0 = (w - LOGO) // 2, (h - LOGO) // 2
    for y in range(h):
        t = y / max(h - 1, 1)
        row = bytearray(bytes(int(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) * w)
        ly = y - y0
        if logo and 0 <= ly < LOGO:
            src = logo[ly * (LOGO * 4 + 1) + 1 : (ly + 1) * (LOGO * 4 + 1)]
            for x in range(LOGO):
                r, g, b, a = src[x * 4 : x * 4 + 4]
                if a:
                    o = (x0 + x) * 3
                    row[o : o + 3] = bytes((c * a + d * (255 - a)) // 255 for c, d in zip((r, g, b), row[o : o + 3]))
        out += b"\0" + row
    return bytes(out)


# Steam's name of each image after the appid -> the start screen's file for it (--art: launcher.cpp steam_art_draw)
ART = {"p.png": "portrait.png", ".png": "wide.png", "_hero.png": "hero.png", "_logo.png": "logo.png",
       "_icon.png": "icon.png"}  # fmt: skip
SIZES = {"p.png": (600, 900, True), ".png": (920, 430, True), "_hero.png": (1920, 620, False)}


def write_art(grid: Path, appid: int, art: Path | None = None) -> Path:
    """The library images and the icon in grid/ for a shortcut's appid; the icon's path. From art/ (the start screen's
    drawing, in its look) when given, else drawn here (the logo on a gradient). An image is written when absent, or
    when it is still the one this script wrote last (its sha256 in <appid>_mkw-recomp.txt): a newer drawing replaces
    ours, never the player's own (SteamGridDB's, or one set in Steam)."""
    grid.mkdir(parents=True, exist_ok=True)
    mark = grid / f"{appid}_mkw-recomp.txt"
    ours = (
        dict(line.split(" ", 1)[::-1] for line in mark.read_text().splitlines() if " " in line)
        if mark.is_file()
        else {}
    )
    logo = None
    for suffix, src in ART.items():
        target = grid / f"{appid}{suffix}"
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != ours.get(target.name):
            continue  # the player's own
        if art and (art / src).is_file():
            data = (art / src).read_bytes()
        else:
            logo = logo or icon.render(LOGO, 2)
            w, h, with_logo = SIZES.get(suffix, (LOGO, LOGO, None))
            data = (
                png(LOGO, LOGO, logo, True)
                if with_logo is None
                else png(w, h, tile(w, h, logo if with_logo else None), False)
            )
        write_new(target, data)
        ours[target.name] = hashlib.sha256(data).hexdigest()
    mark.write_text("".join(f"{h} {n}\n" for n, h in sorted(ours.items())))
    return grid / f"{appid}_icon.png"


def write_new(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(".part")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)   # no .part left beside the file
        raise


def same_path(a: str, b: str) -> bool:
    """Two program paths as Steam's "Exe" holds them: on Windows the same file in any letter case."""
    return os.path.normcase(a) == os.path.normcase(b) if os.name == "nt" else a == b


def add(vdf: Path, name: str, exe: str, start_dir: str, icon_path: str = "") -> None:
    try:
        root = read_map(vdf.read_bytes(), 0)[0] if vdf.is_file() and vdf.stat().st_size else {}
    except (IndexError, struct.error, UnicodeDecodeError) as e:
        raise ValueError(f"{vdf.name} contains incomplete or invalid Steam shortcut data") from e
    shortcuts = root.get("shortcuts", {})
    if root.keys() - {"shortcuts"} or not isinstance(shortcuts, dict) or any(
        not isinstance(row, dict) for row in shortcuts.values()
    ):
        raise ValueError(f"{vdf.name} contains incomplete or invalid Steam shortcut data")
    rows = list(shortcuts.values())
    quoted = f'"{exe}"'
    grid = vdf.parent / "grid"

    def ours(r: dict) -> bool:
        """A shortcut this script added before, under another program path (a moved AppImage, the launcher's button
        and a script both used): its name, and the record of its images (write_art) in grid/. Steam writes the name's
        key as "appname"; a shortcut the player made keeps no record and stays."""
        uid = struct.unpack("<I", struct.pack("<i", r.get("appid", 0)))[0] if isinstance(r.get("appid"), int) else 0
        named = r.get("AppName", r.get("appname")) == name
        return named and (grid / f"{uid}_mkw-recomp.txt").is_file()

    replaced = [i for i, r in enumerate(rows) if same_path(r.get("Exe", r.get("exe", "")), quoted) or ours(r)]
    appid = zlib.crc32((quoted + name).encode()) | 0x80000000
    new = {
        "appid": struct.unpack("<i", struct.pack("<I", appid))[0], "AppName": name, "Exe": quoted,
        "StartDir": f'"{start_dir}"', "icon": icon_path or exe, "ShortcutPath": "", "LaunchOptions": "", "IsHidden": 0,
        "AllowDesktopConfig": 1, "AllowOverlay": 1, "OpenVR": 0, "Devkit": 0, "DevkitGameID": "",
        "DevkitOverrideAppID": 0, "LastPlayTime": 0, "FlatpakAppID": "", "tags": {},
    }  # fmt: skip
    if replaced:
        # Updated where it is: what the player set on it in Steam (launch options, categories, hidden, the
        # overlay, last played) stays; only what this script owns changes. Steam writes some keys in lower case.
        old = rows[replaced[0]]
        for key in ("appid", "AppName", "Exe", "StartDir", "icon"):
            for k in [k for k in old if k.lower() == key.lower()]:
                del old[k]
        rows[replaced[0]] = {**new, **old, **{k: new[k] for k in ("appid", "AppName", "Exe", "StartDir", "icon")}}
        rows = [r for i, r in enumerate(rows) if i not in replaced[1:]]   # replaced, not doubled
    else:
        rows.append(new)
    data = b"\x00shortcuts\x00" + write_map({str(i): r for i, r in enumerate(rows)}) + b"\x08"
    if vdf.is_file():
        write_new(vdf.with_suffix(".vdf.bak"), vdf.read_bytes())   # the player's shortcuts as they were, once
    tmp = vdf.with_suffix(".vdf.part")
    try:
        tmp.write_bytes(data)
        tmp.replace(vdf)  # never a half-written file Steam would drop every shortcut from
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # launcher_tools.cpp reads this pipe as UTF-8
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--name", required=True)
    a.add_argument("--exe", required=True)
    a.add_argument("--dir", required=True)
    a.add_argument("--art", type=Path, help="the library images the start screen drew (launcher.cpp steam_art_draw)")
    args = ap.parse_args()
    steam = steam_dir()
    try:
        users = []
        if steam is not None:
            try:
                profiles = (steam / "userdata").iterdir()
                users = [u for u in profiles if u.name.isdigit() and u.name != "0" and u.is_dir()]
            except FileNotFoundError, NotADirectoryError:
                pass
        if not users:
            print("error nosteam", flush=True)
            sys.exit(1)
        if steam_running(steam):
            print("error running", flush=True)
            sys.exit(1)
        appid = zlib.crc32((f'"{args.exe}"' + args.name).encode()) | 0x80000000
        updated = 0
        first_error = None
        for u in users:
            try:
                (u / "config").mkdir(exist_ok=True)
                art = write_art(u / "config/grid", appid, args.art)
                add(u / "config/shortcuts.vdf", args.name, args.exe, args.dir, str(art))
            except (OSError, ValueError) as e:
                if first_error is None:
                    first_error = e
            else:
                updated += 1
        if not updated and first_error is not None:
            raise first_error
    except (OSError, ValueError) as e:
        print("error io", e, flush=True)
        sys.exit(1)
    skipped = len(users) - updated
    if skipped:
        print("done", updated, skipped, flush=True)
    else:
        print("done", updated, flush=True)


if __name__ == "__main__":
    main()
