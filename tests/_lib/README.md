# tests/_lib

Helpers the tests share. `pyproject.toml` puts this folder and `ui/` on pytest's path, so a test imports them by name
(`import srccut`) from any folder of the mirror.

| File | What it is |
|---|---|
| `srccut.py` | Cut a function or section of `runtime/` out of its real source and build it alone with a harness and stubs: the C test that answers a runtime question in seconds instead of a game run |
| `winenv.py` | The environment of a Windows program run under Wine: the shared prefix in `build/test-cache/wine`, created when missing |
| `test_srccut.py` | `srccut.py`'s own test: braces inside strings, characters and comments do not end a cut |
| `tracked_guard.py` | The pytest plugin every run loads (`-p tracked_guard` in `pyproject.toml`): the run fails naming any tracked file a test changed (09/12/2026: a fixture emptied `docs/project/performance.tsv`) |
| `test_tracked_guard.py` | `tracked_guard.py`'s own test, in a throwaway git repository: a write to a tracked file fails the run, one under `tmp_path` passes |
| `probe_build.py` | A compile command with a hang guard (the Windows probe builds could hang in the linker) |
| `nupkit.py` | `layered_nup`: a `.nup` of several titles written as `runtime/sdk/fs/nup.c` reads it |
| `sass_insn.py` | `ins("IABS", Rd=1, Rb=2)`: SM86 instructions built by hand with the decoder's fields, for the translator's tests (no SASS assembler in the repo) |
| `fake_mkw.py` | A fake `mkw` that writes a scripted run log and `frames.tsv`, for the run layer's tests (`tests/tools/runner`) |
| [ui/](ui/README.md) | The native UI's golden-image harness: a CPU rasteriser of ImGui draw data and the PNG comparison |
