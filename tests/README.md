# tests

Tests that need neither the game nor a GPU, run by the CI on Linux and Windows (`.github/workflows/ci.yml`) and, for
the files a commit changes, by the pre-commit hook. The back end's regression test runs over captures instead
(`tools/test/`).

## Where a test goes

`tests/` mirrors the source tree, so the place and name of a test follow from what it checks
(`tools/tests/layout.py` refuses anything else, in the pre-commit and the CI):

| Piece | Rule | Example |
|---|---|---|
| Folder | the source's folder under `tests/` | `runtime/sdk/fs/nup.c` → `tests/runtime/sdk/fs/` |
| Test | `test_<stem>.py`, or `test_<stem>_<aspect>.py` for one side of it; `test_<folder>[_aspect].py` for a whole folder | `test_nup.py`, `test_patches_hud.py`, `test_kit.py` |
| Program a test builds | the name of its `test_*.py` (or that name and a suffix), `.c`/`.cpp`/`.h` | `test_nup.c`, `test_renhdrum_host_win_dll.c` |
| Images compared with | `golden/` beside the test | `tests/runtime/ui/kit/golden/` |
| Shared helpers | [_lib/](_lib/README.md), importable by name from any test | `srccut`, `probe_build` |
| Fixtures of one folder | `conftest.py` in it | `tests/tools/runner/conftest.py` |

Only pytest runs tests: a C or C++ test is a `test_*.py` that builds and runs its program. A test of runtime code cuts
the function out of its real source with `srccut.py` and says which file it checks (`SOURCE = ROOT / "runtime/..."`),
so a fix is tested as written. The pre-commit hook builds the cut-out tests of a commit a second time with gcc
(`SRCCUT_CC`), which evaluates a call's arguments right to left as the Windows CI does: a harness printing a value
beside the call that changes it (`printf("%d %d", f(), n)`) fails there, so each call goes before its `printf`. A `fix` or `feat` commit that changes code without a test says why in a
`No-test: <reason>` line (`tools/tests/notest.py`, in the commit-msg hook and the CI).

A test writes under `tmp_path` only: `tests/_lib/tracked_guard.py` fails the run when a tracked file changed during it. A tool
whose module constant (`DATA = ROOT / ...`) a test points elsewhere reads it when called, never as an argument's
default (`def load(path=DATA)` keeps the real file: on 09/12/2026 it emptied `docs/project/performance.tsv`).

The tests of some files (their mirror and the tests that cite them): `uv run tools/tests/affected.py FILE...`. The
pre-commit hook runs those of the staged files, and `tools/runner/need.py` those of the runtime files changed since
the last game run.

The README of every mirror folder is generated from the tests' docstrings (`uv run tools/tests/layout.py --fix`).

| Folder | What it checks |
|---|---|
| [_lib/](_lib/README.md) | Helpers the tests share, and their own tests |
| [recomp/](recomp/README.md) | The recompiler's code patches |
| [runtime/](runtime/README.md) | Pieces of `runtime/` built alone: audio, memory, Vulkan tables, controllers, settings, the native UI |
| [sm86/](sm86/README.md) | The shader translator and the SM86 spec |
| [tools/](tools/README.md) | The tools: setup, mods, runs, the GitHub bot, the hooks |

Usage: `uv run pytest` (one worker per core through pytest-xdist; `-n 0` runs them in series)
