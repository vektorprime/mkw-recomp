"""runtime/ui/launcher/launcher_setup.cpp's check that the package's setup/ came with this program, cut from the real
source and run against a fake recomplauncher.json. A player who updated by extracting only mkw.exe kept the old
version's setup/; the start screen ran its prepare.py, which builds game code for the old runtime, and said "not set
up" after every setup (#1279). Now the setup tools of another version count as missing, with a log line that says why.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_setup.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/launcher_setup.cpp"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char rt_port_version[] = "0.1.26";
static void rt_log(const char *fmt, ...) { (void)fmt; puts("logged"); }
static const char *manifest;
static uint8_t *plat_file_read(const char *path, uint64_t *size) {
    (void)path;
    if (!manifest) return NULL;
    *size = strlen(manifest);
    return (uint8_t *)strdup(manifest);
}
#include "cut.inc"
int main(int argc, char **argv) {
    manifest = argc > 1 ? argv[1] : NULL;
    printf("match %d\n", tools_match("."));
    printf("match %d\n", tools_match("."));
    return 0;
}
"""

ARGS = '{\n  "prepare": {\n    "args": [\n      "-I",\n      "--port",\n      "%s"\n    ]\n  }\n}\n'


def test_setup_tools_of_another_version_are_not_used(tmp_path: Path) -> None:
    cut = "\n".join(srccut.function(SOURCE, head) for head in ("static bool manifest_port(", "static bool tools_match("))
    exe = srccut.build(tmp_path, HARNESS, {"cut.inc": cut}, flags=("-x", "c++", "-std=gnu++17"))

    def lines(*args: str) -> list[str]:
        r = srccut.run(exe, *args)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout.splitlines()

    assert lines(ARGS % "0.1.26") == ["match 1", "match 1"]
    assert lines(ARGS % "0.1.25") == ["logged", "match 0", "match 0"]   # logged once
    assert lines() == ["match 1", "match 1"]   # build/mkw of a source checkout: no manifest
    assert lines('{"prepare": {"args": ["-I"]}}') == ["match 1", "match 1"]   # a manifest without --port
