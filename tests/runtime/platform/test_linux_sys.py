"""Linux system queries of runtime/platform/linux_sys.c, cut from the real source, with /sys/class/drm and
/sys/class/hwmon moved to a tree built in the test:

- plat_stderr_path: stderr redirected to a file is the game's log, unless that file is the desktop session's own
  (~/.xsession-errors, ~/.wayland-errors): then logs/mkw.log is kept (#993). A pipe is no file.
- plat_gpu_vram_mib: the VRAM of the card with the device's vendor and id (an integrated GPU's carve-out counts,
  84c1f833); connectors (card0-DP-1) and other vendors are skipped.
- find_gpu: of the cards with gpu_busy_percent, the one with the most VRAM in use. find_cpu_temp: k10temp, coretemp or
  zenpower before the first other sensor.
- plat_heap_stats: glibc's mallinfo2, looked up at run time (the release builds against glibc 2.31, 7e49ba8f), read
  with its own layout: a 64 MiB block shows in use and mapped.

Usage: uv run pytest tests/runtime/platform/test_linux_sys.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

import srccut

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux's /proc, /sys and glibc")

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/linux_sys.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int plat_file_exists(const char *p) { return access(p, F_OK) == 0; }

#include "sys.inc"

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    if (!strcmp(s, "stderr")) {
        char p[512];
        int ok = plat_stderr_path(p, sizeof p);
        printf("%d %s\n", ok, ok ? strrchr(p, '/') + 1 : "");
    }
    if (!strcmp(s, "vram")) printf("%llu\n", (unsigned long long)plat_gpu_vram_mib(0x1002, 0x1681, NULL));
    if (!strcmp(s, "vram-none")) printf("%llu\n", (unsigned long long)plat_gpu_vram_mib(0x1002, 0x9999, NULL));
    if (!strcmp(s, "gpu")) {
        char p[256];
        find_gpu(p, sizeof p);
        printf("%s\n", strstr(p, "/card") ? strstr(p, "/card") + 1 : "none");
    }
    if (!strcmp(s, "temp")) {
        char p[256];
        find_cpu_temp(p, sizeof p);
        printf("%s\n", strstr(p, "/hwmon/") ? strstr(p, "/hwmon/") + 7 : "none");
    }
    if (!strcmp(s, "heap")) {
        volatile char *b = malloc(64u << 20);
        b[0] = 1;
        uint64_t used, free_b, mapped;
        plat_heap_stats(&used, &free_b, &mapped);
        printf("%d %d\n", used >= (64u << 20), mapped >= used);
        free((void *)b);
    }
    return 0;
}
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def sysfs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("sys")
    drm = root / "drm"
    for card, vendor, device, total, busy, used in [
        ("card0", "0x1002", "0x1681", 512 << 20, "3", 100),  # the 660M: its 512 MiB carve-out
        ("card1", "0x10de", "0x2782", 12 << 30, "40", 900),  # another vendor
        ("card2", "0x1002", "0x73bf", 16 << 30, None, 0),  # same vendor, another device, no gpu_busy_percent
        ("card3", "0x1002", "0x13fe", 512 << 20, "99", 5000),  # a BC-250: reading its load is an SMU message
    ]:
        dev = drm / card / "device"
        write(dev / "vendor", vendor + "\n")
        write(dev / "device", device + "\n")
        write(dev / "mem_info_vram_total", f"{total}\n")
        write(dev / "mem_info_vram_used", f"{used}\n")
        if busy:
            write(dev / "gpu_busy_percent", busy + "\n")
    write(drm / "card0-DP-1" / "device" / "vendor", "0x1002\n")  # a connector: no device of its own
    hwmon = root / "hwmon"
    for mon, name in [("hwmon0", "acpitz"), ("hwmon1", "nvme"), ("hwmon2", "k10temp"), ("hwmon3", "amdgpu")]:
        write(hwmon / mon / "name", name + "\n")
        write(hwmon / mon / "temp1_input", "45000\n")
    return root


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory, sysfs: Path) -> Path:
    cut = (
        srccut.function(SOURCE, "int plat_stderr_path(")
        + srccut.function(SOURCE, "int read_u64_file(")
        + srccut.function(SOURCE, "static void find_cpu_temp(")
        + srccut.function(SOURCE, "int plat_gpu_no_smu(")
        + srccut.function(SOURCE, "int plat_drm_dev_no_smu(")
        + srccut.function(SOURCE, "static void find_gpu(")
        + srccut.function(SOURCE, "uint64_t plat_gpu_vram_mib(")
        + srccut.between(SOURCE, "typedef struct { size_t arena", "size_t plat_private_census(")
    )
    cut = cut.replace('"/sys/class/drm', f'"{sysfs}/drm').replace('"/sys/class/hwmon', f'"{sysfs}/hwmon')
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("linux_sys"), HARNESS, {"sys.inc": cut}, flags=flags)


def run(exe: Path, case: str, stderr: int | Path = subprocess.DEVNULL) -> str:
    if isinstance(stderr, Path):
        with stderr.open("w") as f:
            r = subprocess.run([str(exe), case], stderr=f, stdout=subprocess.PIPE, text=True)
    else:
        r = subprocess.run([str(exe), case], stderr=stderr, stdout=subprocess.PIPE, text=True)
    assert r.returncode == 0
    return r.stdout.strip()


def test_stderr_to_a_file_is_the_log(exe: Path, tmp_path: Path) -> None:
    assert run(exe, "stderr", tmp_path / "mkw-run.log") == "1 mkw-run.log"


@pytest.mark.parametrize("name", [".xsession-errors", ".xsession-errors.old", ".wayland-errors"])
def test_the_desktop_sessions_log_is_not_the_games(exe: Path, tmp_path: Path, name: str) -> None:
    assert run(exe, "stderr", tmp_path / name) == "0"  # #993


def test_stderr_to_a_pipe_is_no_log(exe: Path) -> None:
    assert run(exe, "stderr", subprocess.PIPE) == "0"


def test_vram_of_the_device_with_its_vendor_and_id(exe: Path) -> None:
    assert run(exe, "vram") == "512"
    assert run(exe, "vram-none") == "0"  # the vendor's other cards are not this device


def test_load_gpu_is_the_busiest_card_with_gpu_busy_percent(exe: Path) -> None:
    assert run(exe, "gpu") == "card1/device"  # not the BC-250 beside it, though more of its VRAM is in use


def test_cpu_temperature_from_the_cpus_sensor(exe: Path) -> None:
    assert run(exe, "temp") == "hwmon2/temp1_input"


def test_heap_stats_read_mallinfo2_with_its_layout(exe: Path) -> None:
    assert run(exe, "heap") == "1 1"
