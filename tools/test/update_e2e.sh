#!/usr/bin/env bash
# The start screen's update end to end on Linux: a game folder already set up (FOLDER, copied by reflink), the package
# LABEL as the version installed, and the same package offered as a newer release by tools/test/fake_release.py; the
# start screen takes the offer (MKW_LAUNCHER_UPDATE), sets it up beside (prepare.py --next), presses Restart with it
# (MKW_LAUNCHER_RESTART) and the new start swaps the prepared files in.
# Why: the background update (launcher_update.cpp) could only be tried once a published release carried it.
# Output: scratchpad/upd/e2e-LABEL/ (xdg/mkw-recomp the game folder, launcher.log the program's output); at the end
# the lines of the update and the setup-state's port.
# Usage: tools/test/update_e2e.sh FOLDER LABEL [SECONDS]   e.g. scratchpad/upd/run-0.1.13-dacd hd 1200
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
folder=$(readlink -f "${1:?usage: update_e2e.sh FOLDER LABEL [SECONDS]}")
label=${2:?usage: update_e2e.sh FOLDER LABEL [SECONDS]}
limit=${3:-1200}
pkg=$root/build/release/mkw-recomp-$label-x86_64.AppImage
out=$root/scratchpad/upd/e2e-$label
port=8765
[ -f "$folder/setup-state.json" ] || { echo "$folder: no setup there" >&2; exit 1; }
[ -x "$pkg" ] || { echo "$pkg: no package (tools/build/pack.sh $label)" >&2; exit 1; }

# The version the package says it is: the offer's tag must be that, or the swap drops the prepared files (nextsetup.py
# promote compares the --next run's port with the new start's)
ver=$(strings "$pkg" | grep -m1 -oE '^0\.[0-9]+\.[0-9]+(-[0-9]+-g[0-9a-f]+)?(-dirty)?$' || true)
[ -n "$ver" ] || ver=$(git -C "$root" describe --tags --always "$(git -C "$root/scratchpad/pack-wt" rev-parse HEAD)" | sed 's/^v//')
rm -rf "$out"
mkdir -p "$out/xdg"
cp -a --reflink=auto "$folder" "$out/xdg/mkw-recomp"
cp --reflink=auto "$pkg" "$out/mkw-recomp.AppImage"
# the folder counts as set up by this version: the start offers the update instead of setting up again
sed -i -E "s/\"port\": \"[^\"]*\"/\"port\": \"$ver\"/" "$out/xdg/mkw-recomp/setup-state.json"
grep -q '"port"' "$out/xdg/mkw-recomp/setup-state.json" ||
    sed -i -E "0,/^\{/s//{\n \"port\": \"$ver\",/" "$out/xdg/mkw-recomp/setup-state.json"

uv run "$root/tools/test/fake_release.py" "$pkg" --tag "v$ver" --port $port > "$out/server.log" 2>&1 &
server=$!
trap 'kill $server 2>/dev/null || true' EXIT
curl -sf --retry 10 --retry-connrefused --retry-delay 1 "http://127.0.0.1:$port/releases/latest" > /dev/null

echo "update_e2e: $label as $ver offered over itself (as 0.1.12), folder $out/xdg/mkw-recomp"
# MKW_UPDATE_AS makes the package older than the offer: 0.1.12, since update.py compares major.minor.patch only and
# reads $ver (0.1.13-N-g...) as 0.1.13 (18/11/2026: "as 0.1.13" got "update: latest"); the relaunch execs the new
# AppImage, which inherits the environment: the second start's update check finds itself as latest only without
# MKW_UPDATE_AS, so MKW_LAUNCHER_EXIT_AFTER_SETUP quits once its swap setup ends
# from $out: the end shot (MKW_LAUNCHER_EXIT_AFTER_SETUP) goes to the current folder, launcher.png-end.png
cd "$out"
env XDG_DATA_HOME="$out/xdg" MKW_BACKGROUND_WINDOW=1 MKW_UPDATE_CHECK=1 MKW_UPDATE_AS=0.1.12 MKW_UPDATE_API="http://127.0.0.1:$port" \
    MKW_LAUNCHER_UPDATE=1 MKW_LAUNCHER_RESTART=1 MKW_LAUNCHER_EXIT_AFTER_SETUP=1 \
    timeout "$limit" "$out/mkw-recomp.AppImage" > "$out/launcher.log" 2>&1 < /dev/null || echo "update_e2e: exit $?"
grep -E "update:|launcher: (the|start|quit|play)|setup:" "$out/launcher.log" | grep -v progress | tail -40 || true
grep -o '"port": "[^"]*"' "$out/xdg/mkw-recomp/setup-state.json" || true
ls "$out/xdg/mkw-recomp" | tr '\n' ' '
echo
