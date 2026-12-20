"""The device extensions FSR 4's Linux library needs, decided in runtime/gfx/vk/device/vk_device.c (fsr4_device_exts),
cut from the real source and given each case: VK_EXT_descriptor_buffer and VK_KHR_compute_shader_derivatives only when
the start rule holds (MKW_TEMPORAL fsr4 at the start, the library found) and the GPU has them; never for anyone else,
whatever the GPU has; MKW_FFX_COMPUTE_DERIV=0 keeps the derivatives off; the older rule (MKW_FFX_LIBRARY or
MKW_FFX_FG_LIBRARY, source-provider experiments) still enables the derivatives on its own.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_device.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_device.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>

#include "exts.inc"

int main(int argc, char **argv) {
    (void)argc;
    int db = -1, deriv = -1;
    int held = fsr4_device_exts(atoi(argv[1]), atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), atoi(argv[5]), &db, &deriv);
    printf("%d %d %d\n", held, db, deriv);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"exts.inc": srccut.function(SOURCE, "static int fsr4_device_exts(")}
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_device"), HARNESS, cuts, flags=flags)


# (wants: the start rule, ffx_library: the older rule, the GPU has descriptor buffers, it has the derivatives,
# MKW_FFX_COMPUTE_DERIV=0) -> (the rule held, descriptor buffers enabled, derivatives enabled)
@pytest.mark.parametrize(
    ("given", "enabled"),
    [
        ((0, 0, 1, 1, 0), (0, 0, 0)),  # not asked for: nothing, whatever the GPU has (the anti-goal)
        ((1, 0, 1, 1, 0), (1, 1, 1)),  # asked for, the GPU has both
        ((1, 0, 1, 0, 0), (1, 1, 0)),  # only descriptor buffers
        ((1, 0, 0, 1, 0), (1, 0, 1)),  # only the derivatives
        ((1, 0, 0, 0, 0), (1, 0, 0)),  # neither: the rule held, the library is told so
        ((1, 0, 1, 1, 1), (1, 1, 0)),  # MKW_FFX_COMPUTE_DERIV=0
        ((0, 1, 1, 1, 0), (0, 0, 1)),  # MKW_FFX_LIBRARY's own rule, as before
        ((0, 1, 1, 1, 1), (0, 0, 0)),
        ((0, 1, 1, 0, 0), (0, 0, 0)),
    ],
)
def test_fsr4_device_exts(exe: Path, given: tuple[int, ...], enabled: tuple[int, int, int]) -> None:
    r = srccut.run(exe, *map(str, given))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == list(map(str, enabled))
