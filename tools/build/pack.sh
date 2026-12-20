#!/usr/bin/env bash
# Packs a release (the Windows zip and the Linux AppImage) from HEAD in a clean worktree, never from the working tree.
# Why: on 10/11/2026 v0.1.4 took four tries: another session's half-done changes sat in runtime/ and recomp/, so the
# package had to come from a worktree, and that worktree lacked build/win, build/dist/dl, build/sysroot and
# scratchpad/vma (fetched once, not in git), then the AppImage needs `--sysroot` or its runtime wants the build
# machine's glibc. The worktree is kept in scratchpad/pack-wt and moved to HEAD on each run, so its objects are reused.
# Output: build/release/mkw-recomp-VERSION-{windows-x64.zip,x86_64.AppImage}, to set up from as a player would.
# Usage: tools/build/pack.sh VERSION [windows|linux]   (default both); PACK_REF=<commit> packs that instead of HEAD
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
version=${1:?usage: tools/build/pack.sh VERSION [windows|linux]}
targets=${2:-windows linux}
wt=$root/scratchpad/pack-wt
ref=$(git -C "$root" rev-parse "${PACK_REF:-HEAD}")

log() { printf '%s pack: %s\n' "$(date +%H:%M:%S)" "$*"; }

[ -n "${PACK_REF:-}" ] || [ -z "$(git -C "$root" status --porcelain -- runtime recomp tools sm86)" ] ||
    log "uncommitted changes in runtime/, recomp/, tools/ or sm86/ stay out: the package is HEAD $(git -C "$root" rev-parse --short HEAD)"
# One pack at a time: the worktree is shared (a pack by hand and one by a timer)
exec 9> "$root/scratchpad/pack-wt.lock"
flock 9
if [ -d "$wt" ]; then
    git -C "$wt" checkout -q --detach "$ref"
else
    git -C "$root" worktree add -q --detach "$wt" "$ref"
fi
mkdir -p "$wt/build/dist" "$wt/scratchpad" "$root/build/release"
for dep in build/win build/dist/dl build/sysroot scratchpad/vma; do
    [ -e "$root/$dep" ] || { log "$dep missing here: see tools/build/README.md"; exit 1; }
    ln -sfn "$root/$dep" "$wt/$dep"
done

cd "$wt"
for t in $targets; do
    log "$t from $(git rev-parse --short HEAD)"
    case $t in
        windows)
            uv run tools/build/build.py --dist --runtime-only --target windows
            uv run tools/build/dist.py --target windows
            uv run tools/build/release.py --target windows --version "$version"
            out=mkw-recomp-$version-windows-x64.zip ;;
        linux)
            uv run tools/build/build.py --dist --runtime-only --sysroot build/sysroot
            uv run tools/build/dist.py
            uv run tools/build/release.py --target linux --version "$version"
            out=mkw-recomp-$version-x86_64.AppImage ;;
        *) log "unknown target $t"; exit 1 ;;
    esac
    cp "build/release/$out" "$root/build/release/$out"
    log "build/release/$out"
done
