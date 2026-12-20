# Mario Kart World Recomp on AMD BC-250

This branch (`bc250`) adapts **mkw-recomp** (`v0.1.22+`, game versions `1.8.0` and `1.9.0`) for the **AMD BC-250** (Cyan Skillfish, Zen 2 + RDNA 2 `gfx1013`, 16 GB unified GDDR6).

> **WARNING — Read before running anything on a BC-250:**
> Never run an unpatched official `mkw-recomp` binary `>= v0.1.18` (or `mkw --prewarm`). Since `0.1.18`, upstream reads `amdgpu` hwmon power caps (`power1_cap` / `power2_cap`) at startup and every 300 frames regardless of `MKW_GPU_CLOCKS`. On the BC-250, SMU-backed sysfs reads (`hwmon`, `pp_dpm_*`, `gpu_busy_percent`, `gpu_metrics`) can hard-freeze the board. Always use the BC-250 AppImage from Releases or build from this branch and verify the SMU guard string before launching.

---

## Two Ways to Get Started

Pick whichever path fits you best (both require your own legally dumped Mario Kart World **1.8.0 or 1.9.0** files — **no game files are included**):

1. **[Path 1: Use the Precompiled BC-250 AppImage (Easiest — Includes PGO `-O2` & All BC-250 Speed Boosts)](#quick-start-download-prebuilt-bc-250-binaries-linux-x86_64-only)** — Download the ready-to-run Linux x86_64 AppImage from [Releases](https://github.com/vektorprime/mkw-recomp/releases). It includes our SMU-guarded `-march=znver2` runtime, 64 MiB UMA VMA blocks + isolated 32 MiB recreatable-texture pool + 32 MiB × 12 mesh scratch chunks, automatic LLVM-22 PGO `-O2` setup (using bundled numeric-only sparse profiles for 1.8.0 and 1.9.0, zero game code), and all winning BC-250 env defaults preconfigured in `AppRun`. Just point setup at your 1.8.0 or 1.9.0 dump and apply the [OS memory tweaks](#recommended-linux--os-memory-tweaks-16-gb-unified-ram).
2. **[Path 2: Build & Run From Source (Custom PGO / Development)](#prerequisites-building-from-source-on-arch--cachyos)** — Clone this repo, compile the runtime and a custom-trained PGO `-O2` + `-march=znver2` `mkwgame.so`, and launch with the recommended env vars and OS memory tweaks.

---

## What This Branch Changes Over Upstream

1. **BC-250 SMU Guard (`runtime/platform/linux_sys.c`, `vk_pstate.c`, `clk_probe.c`):** Detects PCI IDs `1002:13fe` and `1002:143f` via PCI config space and skips all SMU-backed reads (power caps, pstate/clock control, `gpu_busy_percent`, `pp_dpm_sclk`). Logs `power firmware is asked nothing`.
2. **2-Player Parallel Write-Back Fix (`vk_mem_wback.c`):** Ensures parallel fence write-backs (`MKW_WB_PAR`) remove the exact pending entry they took rather than a twin entry, preventing trapped pages in 2-player races.
3. **Texture Disk Spill Off by Default (`memory_spill.c`):** Sets `MKW_MEM_SPILL` default to `0` (`MKW_MEM_SPILL=1` re-enables). On 16 GB shared RAM in 2-player, spilled texture pages fall out of the page cache and cause mid-frame disk reads under a lock.
4. **64 MiB UMA VMA Blocks + Isolated 32 MiB Recreatable-Texture Pool + 32 MiB × 12 Mesh Scratch (`vk_device.c`, `vk_headroom.c`, `vk_tex_image.c`, `vk_mesh_cs.c`):** Lowers VMA's large-heap block size from 256 MiB to 64 MiB on integrated GPUs (`MKW_VMA_BLOCK_MIB`), isolates CPU-backed recreatable textures into a dedicated 32 MiB `minBlockCount = 0` pool (`MKW_UMA_TEX_POOL_MIB`) so `MKW_TEX_RACE_PURGE=1` and `MKW_TEX_PRESSURE=1` empty blocks and return RAM to Linux, and sizes mesh scratch chunks at `32 MiB × 12` (`== blockSize / 2`) so 2P–4P parallel chunk recording never triggers dedicated `vkAllocateMemory` churn.
5. **Zen 2 Target + Automatic PGO `-O2` Setup (`tools/build/build.py`, `tools/prepare/gamecode.py`, `tools/build/pgo/mkw-180-bc250.proftext.zst` + `mkw-190-bc250.proftext.zst`):** Compiles both the runtime and `mkwgame.so` with `-march=znver2` and automatically builds `mkwgame.so` at PGO `-O2` during AppImage setup (`MKW_SETUP_PGO=0` disables).
6. **BC-250 Defaults Preconfigured in `AppRun` (`tools/build/release.py`):** Sets all tested BC-250 env defaults (`MKW_REPLAY_PAR_DRAWS=128`, `MKW_REPLAY_PAR_HEAD=0`, `MKW_REPLAY_PAR_THREADS=5`, `MKW_WB_PAR=3`, `MKW_GPU_MEM_LIMIT_HEAP0=3072`, `MKW_GPU_MEM_LIMIT_HEAP1=4608`, `MKW_TEX_RELEASED_MIB=512`, `MKW_UDMABUF=1`, `MKW_TEX_RACE_PURGE=1`, `MKW_TEX_PRESSURE=1`, `MKW_GPU_CRUMBS=0`); any variable set in your environment overrides the default.

*Mario Kart World* (Switch 2, versions 1.0.0, 1.8.0 and 1.9.0) turned into a native program for Linux and Windows. You need
your own copy of the game, dumped from your own console: nothing of the game is in this repository or its releases.
---

## Quick Start: Download Prebuilt BC-250 Binaries (Linux x86_64 Only)

Prebuilt **AMD BC-250 Linux x86_64** binaries (runtime, bundled libraries, PGO setup tools, and tuned `AppRun` defaults — **no game files**) are published on the [Releases](https://github.com/vektorprime/mkw-recomp/releases) page:

- **`mkw-recomp-*-x86_64.AppImage`** — Ready-to-use portable BC-250 AppImage (includes the SMU-guarded `-march=znver2` runtime, 64/32 MiB UMA VMA memory fixes, Steam Runtime `glibc 2.31` libraries, automatic PGO `-O2` setup for your 1.8.0 or 1.9.0 dump, and all BC-250 runtime defaults).
- **`mkw-*-bc250-linux-x86_64`** — Standalone portable runtime binary (for replacing `mkw` inside an extracted package with a matching `mkwgame.id`).

To get started with the prebuilt AppImage:
1. Download the `.AppImage` from [Releases](https://github.com/vektorprime/mkw-recomp/releases) and `chmod +x` it (or extract with `--appimage-extract` if `libfuse2` is not installed).
2. Run setup with your own Mario Kart World **1.8.0 or 1.9.0** dump — setup automatically builds a **PGO `-O2` + `-march=znver2`** `mkwgame.so` (at 6 parallel jobs on 16 GB RAM), `spirv/`, and pre-warms shader libraries.
3. Apply the [Linux / OS Memory Tweaks](#recommended-linux--os-memory-tweaks-16-gb-unified-ram) (`zswap` zstd, THP `madvise`, `vm.compaction_proactiveness=20`, `/dev/udmabuf` permissions) and play — all recommended `MKW_*` env vars are already preconfigured by `AppRun`.

---

## Prerequisites (Building From Source on Arch / CachyOS)

Install the build toolchain and libraries:

Early, and moving fast (12/11/2026):

- It boots, plays the intro movies, goes through the menus and races, on Linux and Windows (x86-64) and on Linux
  AArch64 (its own AppImage, tested on an Adreno 740 handheld).
- The start screen sets the game up from your copy on your machine and holds every setting.
- Races run at 60 fps on high-end GPUs and at 30 on mid-range ones. Measured frame times per GPU:
  [docs/project/performance.md](docs/project/performance.md).
- Known problems: a few menus (mode, character and vehicle select) need work, the kart's shadow misses a frame now
  and then, some audio cuts during movies, and on some AMD drivers the GPU can hang. There is no online play.

## Roadmap

See the [project roadmap](docs/project/roadmap.md) for the current priorities, completed milestones and open work.

## Playing

> **Stuck?** Search the [wiki](https://github.com/adriadam10/mkw-recomp/wiki) first: installation, settings, controls,
> [known errors by their log line](https://github.com/adriadam10/mkw-recomp/wiki/Troubleshooting) and a
> [FAQ](https://github.com/adriadam10/mkw-recomp/wiki/FAQ).

![The start screen once the game is set up](docs/images/launcher-main.png)

![The Game files page, where the setup takes the player's dump](docs/images/launcher-files.png)

1. Dump Mario Kart World 1.0.0, 1.8.0 or 1.9.0 from your Switch 2 (`exefs/` and `romfs/`, decrypted; 1.8.0 and 1.9.0 with the update
   merged into the base RomFS), or the same dump packed as one `.nup` or `.nx` file.
2. Download the launcher from [Releases](https://github.com/adriadam10/mkw-recomp/releases): the `.AppImage` on Linux
   (`-aarch64` on ARM; glibc 2.31 or newer: Debian 11, Ubuntu 20.04, SteamOS and later) or the `.zip` on Windows,
   unpacked into a folder. About 30 GB free.
3. Run it (`chmod +x` the AppImage first), open **Game files**, optionally **Choose game folder** (default on Linux:
   `~/.local/share/mkw-recomp`, or the folder you unpacked the AppImage into with `--appimage-extract`), point it at your
   dump and press **Set up**. The first setup takes a while: it compiles
   the whole game and downloads NVIDIA's `nvdisasm` and `ptxas` (84 MB on Linux, 126 MB on Windows). Then **Play**.
4. New releases are offered on the start screen (**Update to vX**); **Settings → Menu → Check for updates** turns that off.

The launcher checks public releases anonymously. If GitHub limits requests from your network, **Check now**
shows when to try again in local time. For a separate, authenticated quota, set the `MKWRECOMP_GITHUB_TOKEN`
environment variable before starting the launcher. A fine-grained GitHub token with public read-only access is enough.
Keep it out of `mkw.ini` and bug reports. Unset the variable and restart to return to anonymous checks.

With [RecompLauncher](https://github.com/elripalda/RecompLauncher), use **Easy Setup** and select your decrypted
`.nup`, `.nx` or the folder containing `exefs/` and `romfs/`. It builds the game in the game's `recompdata` folder in
your Recomp Library and uses the copy there to rebuild after updates. Allow about 30 GB free in that library.
RecompLauncher handles updates for this installation. The game, its settings and saves stay in that one folder whether
you use Easy Setup or set it up from the start screen, on Windows and on Linux (where the launcher unpacks the AppImage
into the library). Saves from 0.1.18 or older, in the `profile` folder beside `recompdata`, are copied there at the
first start that finds none.

<a href="https://recomplauncher.com/game/mkw-recomp"><img src="https://recomplauncher.com/assets/press/launcher/badge-dark.svg" alt="Get it on RecompLauncher" height="56"></a>

Requirements: x86-64 CPU with AVX2 (without it: the `-windows-x64-noavx2.zip` or `-x86_64-noavx2.AppImage` package, SSE4.2; or, on
Linux, AArch64 with ARMv8.2: LSE, FP16, RCpc, DotProd, CRC32), a GPU with
Vulkan 1.3 (`VK_EXT_mesh_shader` recommended), 16 GB of RAM recommended. In a Docker or Podman container on Linux,
allow `userfaultfd` in the seccomp profile (Docker's default refuses it), or it runs several times slower.

To add your machine to the performance list, open a
[performance report](https://github.com/adriadam10/mkw-recomp/issues/new?template=performance.yml).

## Extra features

Beyond the console, all optional and off (or at the console's value) by default:

- **Display**: any internal resolution, 21:9 / 32:9 / 48:9, AMD FSR 1 scaling, HDR, VSync, mailbox or immediate presentation.
- **DLSS, FSR 3.1 and FSR 4**: NVIDIA DLSS and AMD FSR 3.1 or FSR 4 upscaling (or DLAA / Native AA at full
  resolution), NVIDIA Reflex and AMD Anti-Lag 2, in Graphics > Resolution; on Windows their libraries download from
  NVIDIA's and AMD's own releases when you pick them. FSR 4 on Linux takes a Vulkan build of AMD's library that you
  provide ([upscaling.md](docs/project/upscaling.md#fsr-4)).
- **Frame generation**: frames made between the game's (30 fps shown at 60, or 240), by our own engine, DLSS or
  FSR 3.1. Smoother, not faster; fast motion and the minimap can smear.
- **Frame rate**: 20 and 15 fps besides 60 and 30; Automatic drops to them when frames take too long, so a slow GPU
  keeps the race at real speed. **Low latency** (on by default) starts each frame as late as the GPU allows.
  With the native in-game menu, **Menu frame rate** (Settings → General → Interface) draws it at 30 or 60 fps
  whatever the game's rate, as in 3-4 player split screen or a long load.
- **Graphics**: texture filtering and quality, detail distance, shadow quality.
- **Sound**: 5.1 surround; separate Music, Sound effects and Voices volumes in the Sound tab, applied live; the title
  screen's music original or random among the menu themes at each start.
- **First-person camera**: a race camera from the driver's seat, switched with P (or a controller or wheel button);
  its height, forward offset and tilt are live sliders in the Screen tab.
- **Touch screen**: a PC's touch screen (Steam Deck, laptops) works as the console's; **Settings → Controls → Mouse as
  touch screen** makes the left mouse button touch it instead.
- **Controls**: every key and button rebindable, mouse camera, Nintendo, Xbox or PlayStation icons, motion steering,
  vibration, local multiplayer with one controller each. Switch 2 controllers work over Bluetooth and, on Linux, USB
  (Windows USB: see below). Gyro from a Cemuhook / DSU server (DS4Windows, BetterJoy) is supported, and a **Shake
  Controller** key or button (Settings → Controls) shakes a controller that has no motion sensor. With a racing
  wheel connected, open **Settings → Controls** in the classic interface. Under **Racing wheel**, choose
  **Calibrate pedals, paddles and buttons**. A `gamecontrollerdb.txt` in the game folder is optional for custom SDL
  mappings. **Settings → Controls → Esc opens the menu** off leaves the menu to F1 alone, for front ends such as
  LaunchBox that quit the game with Esc.
- **Pause**: F5 pauses and resumes the game at any moment, as the console's HOME button does (picture and music stop
  where they are). While the game uses the network, as in a LAN race, it runs on out of focus and silent instead, as on
  the console.
- **Hacks**: turbo (F2), skip movies, unlock everything, fixed randomness, straight to time trial or free roam.
- **Languages**: menus in 25 languages; the game also in Catalan, Galician, Basque, Turkish, Vietnamese, Ukrainian,
  Indonesian, Arabic and Hindi.
- **Tools**: performance overlay and a one-click system info for bug reports. The start screen's Tools page backs up
  your saves and imports one from an emulator or a console backup tool (the folder with `Play` inside).

### Switch 2 controllers over USB on Windows

They only start after a command sent to their second USB interface, which Windows leaves without a usable driver.
Once per controller, with [Zadig](https://zadig.akeo.ie/):

1. Plug the controller in and open Zadig.
2. **Options → List All Devices**, pick the controller's **Interface 1** (USB ID `057E` and `2069` Pro Controller,
   `2066`/`2067` right/left Joy-Con, `2073` GameCube). Not Interface 0: replacing it hides the controller from other apps.
3. Driver **WinUSB**, then **Replace Driver**.

The same applies to a virtual controller with those IDs (Switch2Connect's USB/IP mode). To undo it, uninstall that
interface's device in Device Manager with "delete the driver" ticked.

## Mods

The start screen's **Mods** page has two tabs:

- **Find on GameBanana**: Mario Kart World's mods on [GameBanana](https://gamebanana.com/games/22152), with author,
  license, screenshots and description. **Install** downloads only when you ask.
- **Installed**: each mod with an on/off switch; **Import zip / Import folder** takes a mod you already have (`.zip`,
  `.rar` or `.7z` with `romfs/`, `exefs/` and/or `plugin/` inside).

Mods that replace game files (`romfs/`) apply at the next start. Mods that patch the game's code (`exefs/` `.ips` or
`.pchtxt`, such as 200cc or 30 FPS) rebuild the game before you play (a few minutes). Two mods that change the same
file: the page asks which one wins. It also warns about mods that replace graphics settings or shaders.

A mod with a `plugin/` folder carries a native plugin (`.dll` or `.so`) that runs its own program on your computer:
turn it on only if you trust its source. For modders, the API is one header,
[`runtime/plugin/mkw_plugin.h`](runtime/plugin/mkw_plugin.h), explained in the wiki's
[Writing a plugin](https://github.com/adriadam10/mkw-recomp/wiki/Writing-a-plugin); more in the wiki's
[Mods](https://github.com/adriadam10/mkw-recomp/wiki/Mods) page.

Mods are made by others and not tested here: one can crash the game or damage your save. Keep a copy of your save,
report a mod's problems to its author, and when you report a bug here say which mods were on (the log lists them).

## Building from source

Linux, with `uv`, `clang`, `lld`, `ninja`, SDL3, Opus, libvpx, zstd, xxHash, the Vulkan headers and VMA 3.4.0 (details in
[tools/build/README.md](tools/build/README.md)). Put your dump in `game/` (`game/exefs`, `game/romfs`) or set
`MKW_GAME=<dir>`, then from the repo root:

```sh
uv run python recomp/gen.py --exefs game/exefs --jobs 8  # --out/--patches default to the dump's version (1.8.0: build/generated-180, 1.9.0: build/generated-190)
uv run tools/shaders/extract.py && uv run tools/shaders/translate.py
uv run tools/build/build.py              # build/mkw; --target windows builds mkw.exe with llvm-mingw (windeps.py)
build/mkw
```

On Arch / CachyOS, install the build toolchain and libraries:

```bash
sudo pacman -S clang lld llvm compiler-rt ninja uv sdl3 vulkan-icd-loader vulkan-headers opus libvpx zstd
```

You also need:
- `vk_mem_alloc.h` placed in `scratchpad/vma/vk_mem_alloc.h` (see `tools/build/README.md`).
- Your legally dumped Mario Kart World **1.8.0** or **1.9.0** `exefs/` and `romfs/` (or `.nup` package), plus the `spirv/` folder generated by setup.
- Read/write permission on `/dev/udmabuf` (for `MKW_UDMABUF=1` zero-copy pools; kernel needs `CONFIG_UDMABUF=y`).

| Folder | Contents |
|---|---|
| [recomp/](recomp/README.md) | The generator: AArch64 → C |
| [runtime/](runtime/README.md) | What plays the console: kernel, memory, SDK replacements, NVN2 over Vulkan, audio, input, menus, launcher |
| [sm86/](sm86/README.md) | The shader translator: SM86 SASS → GLSL → SPIR-V |
| [i18n/](i18n/README.md) | Menu, start screen and setup texts in every language (gettext `.po`) |
| [tools/](tools/README.md) | Analysis, setup, build, game runs, diagnostics |
| [tests/](tests/README.md) | Tests without the game or a GPU, run in the CI on Linux and Windows |
| [docs/](docs/README.md) | Research, sources, performance |
| [third_party/](third_party/README.md) | Sources built into the Linux runtime: the FidelityFX SDK's FSR 3 upscaler |
| `.github/` | CI, issue and pull request templates |
---

## Building

### Option A: Full Performance Build — PGO `-O2` + `-march=znver2` (Recommended)

Stock `mkwgame.so` compiles ~268k lifted functions at `-O1`. Profile-Guided Optimization compiles it at `-O2` while concentrating the hottest ~1% of blocks into Zen 2's 32 KiB L1i and 4 MiB L3 per CCX.

```bash
git clone https://github.com/vektorprime/mkw-recomp.git
cd mkw-recomp

# 1. Lift the ExeFS to C (~50 seconds; auto-detects 1.8.0 or 1.9.0)
uv run recomp/gen.py --exefs /path/to/exefs --jobs 8

# 2. Build the instrumented training binary (~4–6 minutes)
uv run tools/build/build.py --pgo gen \
  --exefs /path/to/exefs --romfs /path/to/romfs_or_nup --jobs 8

# 3. MANDATORY safety check before running (must print 1)
strings build/mkw | grep -c 'power firmware is asked nothing'
```

**4. Record a training profile:**
Copy `build/mkw` into your game data directory (e.g. `~/.local/share/mkw-recomp/mkw`, backing up any existing binary first) and run it with the environment variables below. Play **1–2 races** (and optionally a 2-player race; FPS will be lower during this run because profiling counters are active), then **exit cleanly** (close the window or `pkill -TERM -x mkw` — do **not** `kill -9`). On exit it writes `build/pgo/raw/mkw-<pid>.profraw`.

```bash
# 5. Merge and check the profile (outputs mkw-180.profdata or mkw-190.profdata)
uv run tools/build/pgo.py merge --exefs /path/to/exefs
uv run tools/build/pgo.py check build/pgo/mkw-190.profdata

# 6. Build the final PGO -O2 + -march=znver2 runtime and mkwgame.so (~8–12 minutes)
#    Use --jobs 6 on 16 GB RAM so clang -O2 stays out of swap.
uv run tools/build/build.py --dist --pgo build/pgo/mkw-190.profdata \
  --exefs /path/to/exefs --romfs /path/to/romfs_or_nup --jobs 6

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

## Recommended Launch Parameters & Environment Variables

> **Using the prebuilt BC-250 AppImage?** All environment variables below are **already preconfigured by `AppRun`** (any variable you set in your environment overrides the default). You only need to pass `--play` if launching directly into the game in SteamOS Game Mode.

### Steam Launch Options (Standalone Binary / Source Build)

Paste this into Steam **Properties → Launch Options** if you are running a standalone `mkw` binary instead of the BC-250 AppImage's `AppRun`:

```bash
MKW_REPLAY_PAR_DRAWS=128 MKW_REPLAY_PAR_HEAD=0 MKW_REPLAY_PAR_THREADS=5 MKW_WB_PAR=3 MKW_GPU_MEM_LIMIT_HEAP0=3072 MKW_GPU_MEM_LIMIT_HEAP1=4608 MKW_TEX_RELEASED_MIB=512 MKW_UDMABUF=1 MKW_TEX_RACE_PURGE=1 MKW_TEX_PRESSURE=1 MKW_GPU_CRUMBS=0 %command% --play
```

### Shell / `test.env` Format

Or export them from an environment file sourced by your launch script:

```bash
# Parallel command recording tuned for Zen 2 (8C/16T)
MKW_REPLAY_PAR_DRAWS=128
MKW_REPLAY_PAR_HEAD=0
MKW_REPLAY_PAR_THREADS=5

# Parallel fence write-backs (2P boost)
MKW_WB_PAR=3

# Leave MKW_REPLAY_CORE at its default (1) so MKW_REPLAY_L3=1 auto-enables on 8-core Zen 2
# (replay + chunk threads on L3 #1 cores 4-7, game + submit + present on L3 #0 cores 0-3).

# Disable per-pass GPU breadcrumbs to cut cross-CCX atomic contention (+1.1 fps, +3.2 1% low)
# Comment this out temporarily if you ever need breadcrumb diagnostics for a GPU hang.
MKW_GPU_CRUMBS=0

# 16 GB unified memory tuning (prevents 2P staging OOM and Knockout Tour swap freezes)
MKW_GPU_MEM_LIMIT_HEAP0=3072
MKW_GPU_MEM_LIMIT_HEAP1=4608
MKW_TEX_RELEASED_MIB=512
MKW_UDMABUF=1               # Zero-copy pools via /dev/udmabuf (huge FPS & hitch win)
MKW_TEX_RACE_PURGE=1        # Purge recreatable textures 6 s after races to return GPU RAM
MKW_TEX_PRESSURE=1          # Evict oldest idle biome textures mid-race (Knockout Tour) at 90% -> 80%
```

### Recommended `mkw.ini` Settings

Under `[display]` in `~/.local/share/mkw-recomp/mkw.ini`:
- `temporal = off` — prevents NVIDIA DLSS probing on AMD
- `vk_present = mailbox`, `vrr = 1`, `fps = auto` — smooth pacing in both 1P (58–60 fps) and 2P (50–51 fps)

### Launching From an Extracted `0.1.20+` AppImage (and SteamOS Game Mode)

Since `0.1.20`, an extracted AppImage's `AppRun` treats the extracted `squashfs-root/` directory as the game folder and exits immediately if your game data lives in `~/.local/share/mkw-recomp/`. Instead, run `mkw` directly from `~/.local/share/mkw-recomp/` with `LD_LIBRARY_PATH=/path/to/squashfs-root/lib` and pass `--play` to skip the mouse-only launcher window. In SteamOS Game Mode (gamescope), if launching via a wrapper script with `--play`, tag the window with `xprop -id <win> -f STEAM_GAME 32c -set STEAM_GAME "$SteamAppId"` so gamescope keeps the game window in front of Steam.

### First-Launch Verification

Check `~/.local/share/mkw-recomp/logs/mkw.log` after your first launch:
- `power firmware is asked nothing` (and **no** `power1_cap` anywhere)
- `MKW_MEM_SPILL off, the BC-250 build's default`
- `VMA large-heap block size 64 MiB (MKW_VMA_BLOCK_MIB)`
- `UMA recreatable texture pool made (32 MiB blocks...)`
- `the recording on the 4 cores of the replay thread's L3 (0xff00)... (MKW_REPLAY_L3)`
- `zero-copy pools on (MKW_UDMABUF)`
- `texture purge out of races on (MKW_TEX_RACE_PURGE...)`
- `VRAM pressure eviction on (MKW_TEX_PRESSURE...)`
- `heap 0 limited to 3072 MiB` / `heap 1 limited to 4608 MiB`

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
| CPU | AArch64→C lifter based on [totk-pc-recomp](https://github.com/valentderah/totk-pc-recomp)'s (MIT), extended to ARMv8.1-8.3 (LSE atomics, CAS, LDAPR; PAC as identity, MTE tags as 0) | Same engine family, already scales to a large executable |
| System | The SDK's `nn::*` functions replaced by name, signatures from the mangled names of `main`'s 1 289 imports | No console services to emulate |
| Graphics | NVN2 over Vulkan: 529 of its 699 functions share their name with NVN1; 170 are new | Recompilation, not GPU emulation |
| Shaders | Our own SM86→SPIR-V translator, offline, with a decoder generated from the DocumentSASS / nvsass-disassembler specification | Covers mesh/task and what Maxwell lacks |
| Switch 2 extras | HDR automatic when the display is HDR (Settings > Screen > HDR); the touch screen on, as the console's (a PC touch screen, the mouse as an option); DLSS, ray tracing off by default, their NVN2 functions exist but do nothing | Console hardware extras, not needed to play |
| Defaults | The console's look and resolution; lower settings are options | The player chooses |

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
