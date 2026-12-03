# Mario Kart World Recomp on AMD BC-250

This branch (`bc250`) adapts **mkw-recomp** (`v0.1.20+`, game version `1.8.0`) for the **AMD BC-250** (Cyan Skillfish, Zen 2 + RDNA 2 `gfx1013`, 16 GB unified GDDR6).

> **WARNING — Read before running anything on a BC-250:**
> Never run an unpatched official `mkw-recomp` binary `>= v0.1.18` (or `mkw --prewarm`). Since `0.1.18`, upstream reads `amdgpu` hwmon power caps (`power1_cap` / `power2_cap`) at startup and every 300 frames regardless of `MKW_GPU_CLOCKS`. On the BC-250, SMU-backed sysfs reads (`hwmon`, `pp_dpm_*`, `gpu_busy_percent`, `gpu_metrics`) can hard-freeze the board. Always use the BC-250 AppImage from Releases or build from this branch and verify the SMU guard string before launching.

---

## Two Ways to Get Started

Pick whichever path fits you best (both require your own legally dumped Mario Kart World **1.8.0** files — **no game files are included**):

1. **[Path 1: Use the Precompiled BC-250 AppImage (Easiest — Includes PGO `-O2` & All BC-250 Speed Boosts)](#quick-start-download-prebuilt-bc-250-binaries-linux-x86_64-only)** — Download the ready-to-run Linux x86_64 AppImage from [Releases](https://github.com/vektorprime/mkw-recomp/releases). It includes our SMU-guarded `-march=znver2` runtime, 64 MiB UMA VMA blocks + isolated 32 MiB recreatable-texture pool, automatic LLVM-22 PGO `-O2` setup (using a bundled numeric-only sparse profile, zero game code), and all winning BC-250 env defaults preconfigured in `AppRun`. Just point setup at your 1.8.0 dump and apply the [OS memory tweaks](#recommended-linux--os-memory-tweaks-16-gb-unified-ram).
2. **[Path 2: Build & Run From Source (Custom PGO / Development)](#prerequisites-building-from-source-on-arch--cachyos)** — Clone this repo, compile the runtime and a custom-trained PGO `-O2` + `-march=znver2` `mkwgame.so`, and launch with the recommended env vars and OS memory tweaks.

---

## What This Branch Changes Over Upstream

1. **BC-250 SMU Guard (`runtime/platform/linux_sys.c`, `vk_pstate.c`, `clk_probe.c`):** Detects PCI IDs `1002:13fe` and `1002:143f` via PCI config space and skips all SMU-backed reads (power caps, pstate/clock control, `gpu_busy_percent`, `pp_dpm_sclk`). Logs `power firmware is asked nothing`.
2. **2-Player Parallel Write-Back Fix (`vk_mem_wback.c`):** Ensures parallel fence write-backs (`MKW_WB_PAR`) remove the exact pending entry they took rather than a twin entry, preventing trapped pages in 2-player races.
3. **Texture Disk Spill Off by Default (`memory_spill.c`):** Sets `MKW_MEM_SPILL` default to `0` (`MKW_MEM_SPILL=1` re-enables). On 16 GB shared RAM in 2-player, spilled texture pages fall out of the page cache and cause mid-frame disk reads under a lock.
4. **64 MiB UMA VMA Blocks + Isolated 32 MiB Recreatable-Texture Pool (`vk_device.c`, `vk_headroom.c`, `vk_tex_image.c`):** Lowers VMA's large-heap block size from 256 MiB to 64 MiB on integrated GPUs (`MKW_VMA_BLOCK_MIB`) and isolates CPU-backed recreatable textures into a dedicated 32 MiB `minBlockCount = 0` pool (`MKW_UMA_TEX_POOL_MIB`) so `MKW_TEX_RACE_PURGE=1` actually empties blocks and returns RAM to Linux between races.
5. **Zen 2 Target + Automatic PGO `-O2` Setup (`tools/build/build.py`, `tools/prepare/gamecode.py`, `tools/build/pgo/mkw-180-bc250.proftext.zst`):** Compiles both the runtime and `mkwgame.so` with `-march=znver2` and automatically builds `mkwgame.so` at PGO `-O2` during AppImage setup (`MKW_SETUP_PGO=0` disables).
6. **BC-250 Defaults Preconfigured in `AppRun` (`tools/build/release.py`):** Sets all tested BC-250 env defaults (`MKW_REPLAY_PAR_DRAWS=128`, `MKW_REPLAY_PAR_HEAD=0`, `MKW_REPLAY_PAR_THREADS=5`, `MKW_WB_PAR=3`, `MKW_GPU_MEM_LIMIT_HEAP0=3072`, `MKW_GPU_MEM_LIMIT_HEAP1=5120`, `MKW_TEX_RELEASED_MIB=512`, `MKW_UDMABUF=1`, `MKW_TEX_RACE_PURGE=1`, `MKW_REPLAY_CORE=0`, `MKW_GPU_CRUMBS=0`, `MKW_SETUP_NO_WARM=1`); any variable set in your environment overrides the default.

---

## Quick Start: Download Prebuilt BC-250 Binaries (Linux x86_64 Only)

Prebuilt **AMD BC-250 Linux x86_64** binaries (runtime, bundled libraries, PGO setup tools, and tuned `AppRun` defaults — **no game files**) are published on the [Releases](https://github.com/vektorprime/mkw-recomp/releases) page:

- **`mkw-recomp-*-x86_64.AppImage`** — Ready-to-use portable BC-250 AppImage (includes the SMU-guarded `-march=znver2` runtime, 64/32 MiB UMA VMA memory fixes, Steam Runtime `glibc 2.31` libraries, automatic PGO `-O2` setup for your 1.8.0 dump, and all BC-250 runtime defaults).
- **`mkw-*-bc250-linux-x86_64`** — Standalone portable runtime binary (for replacing `mkw` inside an extracted package with a matching `mkwgame.id`).

To get started with the prebuilt AppImage:
1. Download the `.AppImage` from [Releases](https://github.com/vektorprime/mkw-recomp/releases) and `chmod +x` it (or extract with `--appimage-extract` if `libfuse2` is not installed).
2. Run setup with your own Mario Kart World **1.8.0** dump — setup automatically builds a **PGO `-O2` + `-march=znver2`** `mkwgame.so` (at 6 parallel jobs on 16 GB RAM) and `spirv/`, skipping the unsafe GPU warm-up step (`MKW_SETUP_NO_WARM=1`).
3. Apply the [Linux / OS Memory Tweaks](#recommended-linux--os-memory-tweaks-16-gb-unified-ram) (`zswap` zstd, THP `madvise`, `vm.compaction_proactiveness=20`, `/dev/udmabuf` permissions) and play — all recommended `MKW_*` env vars are already preconfigured by `AppRun`.

---

## Prerequisites (Building From Source on Arch / CachyOS)

Install the build toolchain and libraries:

```bash
sudo pacman -S clang lld llvm compiler-rt ninja uv sdl3 vulkan-icd-loader vulkan-headers opus libvpx zstd
```

You also need:
- `vk_mem_alloc.h` placed in `scratchpad/vma/vk_mem_alloc.h` (see `tools/build/README.md`).
- Your legally dumped Mario Kart World **1.8.0** `exefs/` and `romfs/` (plus the `spirv/` folder generated by setup).
- Read/write permission on `/dev/udmabuf` (for `MKW_UDMABUF=1` zero-copy pools; kernel needs `CONFIG_UDMABUF=y`).

---

## Building

### Option A: Full Performance Build — PGO `-O2` + `-march=znver2` (Recommended)

Stock `mkwgame.so` compiles ~268k lifted functions at `-O1`. Profile-Guided Optimization compiles it at `-O2` while concentrating the hottest ~1% of blocks into Zen 2's 32 KiB L1i and 4 MiB L3 per CCX.

```bash
git clone https://github.com/vektorprime/mkw-recomp.git
cd mkw-recomp

# 1. Lift the 1.8.0 ExeFS to C (~50 seconds)
uv run recomp/gen.py --exefs /path/to/exefs --jobs 8

# 2. Build the instrumented training binary (~4–6 minutes)
uv run tools/build/build.py --pgo gen \
  --exefs /path/to/exefs --romfs /path/to/romfs --jobs 8

# 3. MANDATORY safety check before running (must print 1)
strings build/mkw | grep -c 'power firmware is asked nothing'
```

**4. Record a training profile:**
Copy `build/mkw` into your game data directory (e.g. `~/.local/share/mkw-recomp/mkw`, backing up any existing binary first) and run it with the environment variables below. Play **1–2 races** (FPS will be lower during this run because profiling counters are active), then **exit cleanly** (close the window or `pkill -TERM -x mkw` — do **not** `kill -9`). On exit it writes `build/pgo/raw/mkw-<pid>.profraw`.

```bash
# 5. Merge and check the profile
uv run tools/build/pgo.py merge --exefs /path/to/exefs
uv run tools/build/pgo.py check build/pgo/mkw-180.profdata

# 6. Build the final PGO -O2 + -march=znver2 runtime and mkwgame.so (~8–12 minutes)
#    Use --jobs 6 on 16 GB RAM so clang -O2 stays out of swap.
uv run tools/build/build.py --dist --pgo build/pgo/mkw-180.profdata \
  --exefs /path/to/exefs --romfs /path/to/romfs --jobs 6

# 7. MANDATORY safety check on the final runtime (must print 1)
strings build/dist/linux/mkw | grep -c 'power firmware is asked nothing'
```

**8. Install all three files together** into your game folder (e.g. `~/.local/share/mkw-recomp/`):
- `build/dist/linux/mkw`
- `build/dist/linux/mkwgame.so`
- `build/dist/linux/mkwgame.id`

> **Note:** PGO `-O2` + `-march=znver2` changes `mkwgame.id`, so `mkw`, `mkwgame.so`, and `mkwgame.id` from the same build must be kept together.

### Option B: Fast Runtime-Only Build (~20 seconds, keeps stock `-O1` `mkwgame.so`)

If you already have a stock `v0.1.20` `mkwgame.so` built for `-march=x86-64-v3`, revert line 52 of `tools/build/build.py` back to `-march=x86-64-v3` (so `mkwgame.id` stays compatible) and run:

```bash
uv run tools/build/build.py --dist --runtime-only
strings build/dist/linux/mkw | grep -c 'power firmware is asked nothing'  # must print 1
```

Then copy `build/dist/linux/mkw` over the official `mkw` binary **before** launching anything.

---

## Recommended Launch Environment Variables

Export these before starting `mkw` (for example in a `test.env` sourced by your launch script):

```bash
# Parallel command recording tuned for Zen 2 (8C/16T)
MKW_REPLAY_PAR_DRAWS=128
MKW_REPLAY_PAR_HEAD=0
MKW_REPLAY_PAR_THREADS=5

# Parallel fence write-backs (2P boost)
MKW_WB_PAR=3

# Unpin replay thread from Core 7 so all 16 threads are available (+2.4 fps, -1 ms replay lag)
MKW_REPLAY_CORE=0

# Disable per-pass GPU breadcrumbs to cut cross-CCX atomic contention (+1.1 fps, +3.2 1% low)
# Comment this out temporarily if you ever need breadcrumb diagnostics for a GPU hang.
MKW_GPU_CRUMBS=0

# 16 GB unified memory tuning (prevents 2P staging OOM and long-session swap freezes)
MKW_GPU_MEM_LIMIT_HEAP0=3072
MKW_GPU_MEM_LIMIT_HEAP1=5120
MKW_TEX_RELEASED_MIB=512
MKW_UDMABUF=1               # Zero-copy pools via /dev/udmabuf (huge FPS & hitch win)
MKW_TEX_RACE_PURGE=1        # Purge recreatable textures 6 s after races to return GPU RAM
```

In `mkw.ini`, set `temporal = off` under `[display]` so the runtime doesn't probe for NVIDIA DLSS on AMD.

### Launching From an Extracted `0.1.20+` AppImage

Since `0.1.20`, an extracted AppImage's `AppRun` treats the extracted `squashfs-root/` directory as the game folder and exits immediately if your game data lives in `~/.local/share/mkw-recomp/`. Instead, run `mkw` directly from `~/.local/share/mkw-recomp/` with `LD_LIBRARY_PATH=/path/to/squashfs-root/lib` (and pass `--play` when launching from Steam Game Mode to skip the mouse-only launcher window).

### First-Launch Verification

Check `~/.local/share/mkw-recomp/logs/mkw.log` after your first launch:
- `power firmware is asked nothing` (and **no** `power1_cap` anywhere)
- `MKW_MEM_SPILL off, the BC-250 build's default`
- `zero-copy pools on (MKW_UDMABUF)`
- `texture purge out of races on (MKW_TEX_RACE_PURGE...)`
- `heap 0 limited to 3072 MiB` / `heap 1 limited to 5120 MiB`

---

## Tested & Dropped Settings (Leave Off on BC-250)

Measured one-by-one on BC-250 (1P, RADV Mesa 26.2.5) and confirmed slower or unhelpful:

| Setting | Result | Why |
|---|---|---|
| `MKW_PASS_HAZARDS=1` | −0.9 fps | 1P is replay-CPU-bound (`fence/present wait` 0.2 ms), not GPU-bound |
| `MKW_DRAW_CACHE=1` | −1.1 fps, 2.4× more >25 ms frames | RADV push descriptors are faster and lock-free |
| `MKW_REUSE=1` (`MKW_REPLAY_PAR=0`) | 20–25 fps | Requires serial replay; cannot keep up on 3.2 GHz Zen 2 |
| `MKW_TEXPRE=1` | 600–1700 ms upload stalls | Reading raw BC7 from SATA SSD is much slower than RDNA 2 GPU ASTC transcoding |
| `MKW_GUEST_PRIO=1` | −1.9 fps | Preempts `vk replay` / `vk chunks` |
| `MKW_VRAM_HEADROOM=0` | Saves ~426 MiB GTT, −1.9 fps | Moves 256 MiB `vkAllocateMemory` stalls onto replay threads |
| `MKW_SPEC=1` | Overhead only | Stock SPIR-V pack has no specialization constants (0 variants built) |

---

## Recommended Linux / OS Memory Tweaks (16 GB Unified RAM)

GPU GTT allocations (~6–7.5 GB) are unswappable on UMA. These settings prevent the kernel from over-reclaiming and swapping the game out while gigabytes of RAM are still free:

1. **Kernel command line** (with a swapfile or swap partition behind zswap):
   ```
   zswap.enabled=1 zswap.max_pool_percent=25 zswap.compressor=zstd ttm.pages_limit=3670016
   ```
2. **`/etc/tmpfiles.d/thp.conf`** (overrides CachyOS's `defer+madvise` default):
   ```
   w! /sys/kernel/mm/transparent_hugepage/defrag - - - - madvise
   ```
3. **`/etc/sysctl.d/99-compaction.conf`**:
   ```
   vm.compaction_proactiveness = 20
   ```
4. **GPU clock governor:** If using a BC-250 fan/clock governor, setting minimum GPU clock to `1500 MHz` avoids clock-dip stutters in lighter sections.
