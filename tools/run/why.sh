# shellcheck shell=bash
# Sourced by the shell scripts that start a game run (lan2.sh; tools/runner/run.py has its own): a run started by an agent must say
# what it expects to see and what each result means, in MKW_RUN_WHY, and why nothing outside the game answers it,
# in MKW_RUN_NEED (tools/runner/need.py). Rules alone did not hold: on 07/11/2026 the
# session started 22 min after "test the replay without the game first" still launched 59 runs, against 81 replays.
# Only under Claude Code (CLAUDECODE=1); by hand nothing is asked. Each reason goes to build/run/why.log.
# Usage: . tools/run/why.sh NAME
if [ -n "${CLAUDECODE:-}" ] && [ -z "${MKW_RUN_WHY:-}" ]; then
  caps=$(ls "$(dirname "${BASH_SOURCE[0]}")/../../build/cap" 2>/dev/null | tr '\n' ' ')
  echo "${0##*/}: a run needs MKW_RUN_WHY=\"what I expect to see; what I conclude from each result\"." >&2
  echo "A back-end change (replay, translator, textures, memory) is checked on a capture in seconds:" \
    "tools/test/replay.sh build/cap/<name> (captures here: ${caps:-none}; a new one with MKW_CAPTURE)." >&2
  exit 1
fi
# MKW_RUN_NEED and the out-of-game checks (tools/runner/need.py: back-end-only changes go to a replay, cited tests run).
# Not for a replay (NAME --replay, dev/tools/win.sh replay): it is the out-of-game check need.py sends runs to, and no
# kind of MKW_RUN_NEED fits it (09/12/2026: the replay of #1188 on the Windows PC refused). Nor for a probe (--probe-*):
# it starts no game either (11/12/2026: --probe-astc on the Windows PC refused as a run).
if [ -n "${CLAUDECODE:-}" ] && [[ ${1:-} != --replay && ${1:-} != --probe-* ]]; then
  py=${PYTHON:-$(command -v python3 || command -v python)}   # Git Bash on Windows has only python
  "${py:?why.sh: no python to run need.py}" "$(dirname "${BASH_SOURCE[0]}")/../runner/need.py" check     "${MKW_RUN_NAME:-${1:-}}" || exit 1
fi
if [ -n "${MKW_RUN_WHY:-}" ]; then
  why_log=$(dirname "${BASH_SOURCE[0]}")/../../build/run/why.log; mkdir -p "${why_log%/*}"
  printf '%s\t%s\t%s\n' "$(date '+%F %T')" "${MKW_RUN_NAME:-${1:-?}}" "$MKW_RUN_WHY" >> "$why_log"
fi
