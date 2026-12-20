#!/usr/bin/env python3
"""A worktree of origin/main for a change made while the main checkout holds work in progress in the same files: made
with what the build needs, built as a release's runtime is, and removed.

Why: 04/12/2026, uncommitted vk_tex_* changes sat on the files #1091 and #1092 had just changed; the fixes went from a
worktree made by hand, and its build failed first for the missing scratchpad/vma link. The runtime built here
is the package's (`--dist --runtime-only`): it cannot run `--probe-*` (it needs build/sysroot's libvpx and an
mkwgame.so of the same RT_GAME_ID, which only a full build gives), so a probe still needs the main checkout's build.
Commits from the worktree go with `git push origin HEAD:main`.
`game` builds what a run needs (07/12/2026, #388: the package's runtime refused every mkwgame.so on disk, whose
RT_GAME_ID comes from runtime/cpu's headers, and build.py stopped twice: no build/generated, then one generated from
another patches-mkw.txt, which gen.py would have rewritten in the main checkout through a link): game/ linked, the
main checkout's build/generated copied and regenerated for this tree, the full build, then the linked version's
shaders extracted and translated into build/spirv, where the runtime looks (only the programs the main checkout's
build/spirv lacks are translated: --base). Without them every draw is skipped and the picture stays black
(14/12/2026: touch190a/b on 1.9.0, "draws 0/1560" each frame, 1752 programs missing; fnc190 too, unnoticed in a CPU
census). Runs take it with `MKW_RUN_BIN=scratchpad/wt-NAME/build/mkw`. `build` and `game` take minutes and every core:
run them in the background.

Usage: uv run tools/build/wt.py new NAME | build NAME | game NAME [--game DIR] | done NAME
  new   : scratchpad/wt-NAME at origin/main (fetched), with scratchpad/vma linked
  build : the runtime into scratchpad/obj-NAME (about 5 min; run it in the background); prints FAILED/error lines
  game  : the full build with the game code into scratchpad/wt-NAME/build/mkw (gen ~1 min, build ~15 min) and the
          linked version's shaders (a few minutes over the main checkout's)
  done  : the worktree and its objects go
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def out(*cmd: str, cwd: Path = ROOT, check: bool = True, timeout: float | None = None) -> str:
    """cmd's stdout; a failure stops the script with the command and its stderr unless check is False."""
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    if check and p.returncode:
        sys.exit(f"wt: {' '.join(cmd[:3])}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def remove_worktree(wt: Path) -> None:
    """git worktree remove, then what is still written into it. A wineserver of the tests (`build/selector-wine`) saves
    its registry a few seconds after they end, its command line does not name the folder (so pgrep misses it), and git
    then fails with "not empty" after unregistering the worktree (23/11/2026)."""
    out("git", "worktree", "remove", "--force", str(wt), check=False)
    for _ in range(10):
        if not wt.exists():
            break
        time.sleep(1)
        shutil.rmtree(wt, ignore_errors=True)
    out("git", "worktree", "prune")
    if wt.exists():
        sys.exit(f"wt: {wt} could not be removed: something still writes into it")


def paths(name: str) -> tuple[Path, Path]:
    return ROOT / "scratchpad" / f"wt-{name}", ROOT / "scratchpad" / f"obj-{name}"


def new(name: str) -> int:
    wt, _ = paths(name)
    if wt.exists():
        sys.exit(f"wt: {wt} exists (`done {name}` first)")
    out("git", "fetch", "-q", "origin", timeout=300)
    out("git", "worktree", "add", "-q", "--detach", str(wt), "origin/main")
    (wt / "scratchpad").mkdir(exist_ok=True)
    (wt / "scratchpad" / "vma").symlink_to(ROOT / "scratchpad" / "vma")  # downloaded build dependency
    print(f"wt: {wt} at {out('git', 'rev-parse', '--short', 'HEAD', cwd=wt).strip()}")
    return 0


def build(name: str) -> int:
    wt, obj = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    cmd = ["uv", "run", "tools/build/build.py", "--dist", "--runtime-only", "--sysroot", str(ROOT / "build/sysroot"),
           "--out", str(obj)]  # fmt: skip
    r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, check=False)
    bad = [line for line in (r.stdout + r.stderr).splitlines() if "FAILED" in line or "error:" in line]
    print("\n".join(bad[:20]))
    print(f"wt: build {'ok' if r.returncode == 0 else 'FAILED'}: {wt}/build/dist/linux/mkw")
    return r.returncode


def game(name: str, game_dir: str) -> int:
    wt, _ = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    link = wt / "game"
    if not link.exists():
        link.symlink_to(Path(game_dir).expanduser().resolve())
    gen = wt / "build" / "generated"
    if gen.is_symlink():
        gen.unlink()  # gen.py must not write through it into the main checkout
    if not gen.exists():
        gen.parent.mkdir(exist_ok=True)
        shutil.copytree(ROOT / "build" / "generated", gen, symlinks=True)
    sm86 = wt / "build" / "sm86"
    if not sm86.exists():  # the instruction spec translate.py reads, made locally from nvdisasm: shared read-only
        sm86.symlink_to(ROOT / "build" / "sm86")
    shaders = wt / "build" / "shaders"
    extract =["uv", "run", "tools/shaders/extract.py", "--romfs", str(link / "romfs"), "--exefs", str(link / "exefs"),
               "--out", str(shaders)]  # fmt: skip
    translate = ["uv", "run", "tools/shaders/translate.py", "--shaders", str(shaders), "--out", str(wt / "build/spirv"),
                 "--base", str(ROOT / "build/spirv")]  # fmt: skip
    for cmd in (["uv", "run", "recomp/gen.py", "--exefs", str(link / "exefs")], ["uv", "run", "tools/build/build.py"],
                extract, translate):
        r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, check=False)
        bad = [line for line in (r.stdout + r.stderr).splitlines() if "FAILED" in line or "error:" in line]
        print("\n".join(bad[:20] or (r.stdout + r.stderr).splitlines()[-3:]))
        if r.returncode:
            print(f"wt: {cmd[2]} FAILED ({r.returncode})")
            return r.returncode
    print(f"wt: game ok: MKW_RUN_BIN={wt}/build/mkw")
    return 0


def done(name: str) -> int:
    wt, obj = paths(name)
    if wt.exists():
        remove_worktree(wt)
    shutil.rmtree(obj, ignore_errors=True)
    print(f"wt: {wt.name} removed")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("new", "build", "game", "done"))
    ap.add_argument("name")
    ap.add_argument("--game", default=str(ROOT / "game"), help="game: the copy to link as game/ (default: ours)")
    a = ap.parse_args()
    if a.action == "game":
        sys.exit(game(a.name, a.game))
    sys.exit({"new": new, "build": build, "done": done}[a.action](a.name))


if __name__ == "__main__":
    main()
