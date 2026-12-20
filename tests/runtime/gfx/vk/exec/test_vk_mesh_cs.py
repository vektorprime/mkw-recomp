"""Which form task/mesh draws take (runtime/gfx/vk/exec/vk_mesh_cs.c vk_mesh_cs_on), cut from the source with the
device's driver and features given on the command line:

- AMD's own driver and RADV draw them as compute passes by default, though they have mesh shaders: the native form
  lost the device at the title (dba98687, #88 on Windows 26.10.x; f2895b96, #4 #43 #50 #225 on Mesa 25.2.8 to
  26.2.6); so do Intel's, on Windows and ANV: the native form drew black "explosions" and stripes (#640, #1235);
  NVIDIA keeps them, and a device without takes the compute passes.
- MKW_MESH_COMPUTE=0/1 picks either way, and without buffer device addresses the compute form is off.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_mesh_cs.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_mesh_cs.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Vulkan's driver ids (VkDriverId)
enum { VK_DRIVER_ID_AMD_PROPRIETARY = 1, VK_DRIVER_ID_MESA_RADV = 3, VK_DRIVER_ID_NVIDIA_PROPRIETARY = 4,
       VK_DRIVER_ID_INTEL_PROPRIETARY_WINDOWS = 5, VK_DRIVER_ID_INTEL_OPEN_SOURCE_MESA = 6 };
static struct { int driver_id; } vk_caps;
static struct { int has_mesh, has_buffer_device_address; } ctx;
static const char *mesh_env;
#define vk_ctx() (&ctx)
static const char *cfg_get(const char *k) { (void)k; return mesh_env; }
static void rt_log(const char *f, ...) { (void)f; }

#include "on.inc"

int main(int argc, char **argv) {   // DRIVER HAS_MESH HAS_BDA [MKW_MESH_COMPUTE]
    vk_caps.driver_id = atoi(argv[1]), ctx.has_mesh = atoi(argv[2]), ctx.has_buffer_device_address = atoi(argv[3]);
    mesh_env = argc > 4 ? argv[4] : NULL;
    int on = vk_mesh_cs_on();
    printf("%d\n", on);
    return 0;
}
"""

AMD, RADV, NVIDIA, INTEL_WIN, ANV = 1, 3, 4, 5, 6


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "int vk_mesh_cs_on(void)")
    return srccut.build(tmp_path_factory.mktemp("mesh"), HARNESS, {"on.inc": cut})


@pytest.mark.parametrize(
    ("driver", "mesh", "bda", "env", "compute"),
    [
        (AMD, 1, 1, None, 1),  # dba98687, #88
        (RADV, 1, 1, None, 1),  # f2895b96, #4 #43 #50 #225
        (NVIDIA, 1, 1, None, 0),
        (INTEL_WIN, 1, 1, None, 1),  # #640
        (ANV, 1, 1, None, 1),  # #1235
        (ANV, 0, 1, None, 1),  # no mesh shaders
        (INTEL_WIN, 1, 1, "0", 0),
        (RADV, 1, 1, "0", 0),
        (NVIDIA, 1, 1, "1", 1),
        (RADV, 1, 0, None, 0),  # no buffer addresses: no compute form
    ],
)
def test_the_form_of_a_task_mesh_draw(exe: Path, driver: int, mesh: int, bda: int, env: str | None, compute: int) -> None:
    r = srccut.run(exe, str(driver), str(mesh), str(bda), *([env] if env else []))
    assert r.returncode == 0 and int(r.stdout) == compute, r.stderr
