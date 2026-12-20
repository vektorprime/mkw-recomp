# Performance

How fast the game runs on real machines, each run with the version it ran: the code changes every week, so an old
run says what that build did, not what today's does. MKW asks for 60 fps in races (16.7 ms per frame); on the
console, when a frame takes longer, the game itself drops to 30 fps (33.3 ms), and Settings > Screen > Frame rate on
Automatic does the same here since 0.1.5. A frame time over 33.3 ms means slow motion even at 30: the game counts
each frame as 1/30 s.

Every run is one row of [performance.tsv](performance.tsv) (GitHub shows it as a table with a search box). A
player's row is made from the `mkw.log` attached to the report by `tools/docs/perf_runs.py add N`, not from the
times written in the report (they were often better than the log):

- **race speed**: game seconds per real second inside races, from the log's 5-second `game: speed` lines. 1.00x is
  the console's pace; below 0.98x the race runs in slow motion.
- **fps mean, 1% low, frames over 25 ms**: the log's `frametime: exit` line, written when the game closes normally
  (the last part of the session).
- **lines / lines_3d**: the internal resolution of the screen and of the 3D (with DLSS or FSR the 3D is lower).

Older rows (before 0.1.17) were copied from the reports by hand: their figures are in the `note` column too.

To add your machine, open a [performance report](https://github.com/adriadam10/mkw-recomp/issues/new?template=performance.yml)
with `logs/mkw.log` attached; its row is added with a link to it.

## By GPU

Medians of the runs of each GPU, all versions together (the TSV has each run with its version).

<!-- [[[cog import perf_runs; perf_runs.emit(cog) ]]] -->
| GPU | Runs | Versions | Race speed (median) | FPS mean (median) | 1% low (median) | Internal resolution |
|---|---|---|---|---|---|---|
| RTX 5070 | 10 | 0.1.18 to 0.1.26 | 0.99x | 57 | 35 | 1440p |
| RTX 3060 | 6 | 0.1.6 to 0.1.26 | 0.98x | 59 | 48 | 1080p, 1440p |
| GTX 1650 SUPER | 5 | 0.1.7 to 0.1.23 | 0.94x | 28 | 35 | 720p, 1080p |
| RTX 4080 | 5 | 0.1.13 to 0.1.23 | 0.85x | 53 | 41 | 1080p |
| RTX 5080 | 5 | 0.1.12 to 0.1.23 | 0.91x | 60 | 49 | 900p, 2160p |
| RTX 3060 Laptop | 4 | 0.1.20 to 0.1.26 | 0.97x | 54 | 25 | 1080p |
| RX 6600 XT | 4 | 0.1.13 to source 67e85335 | 0.86x | 52 | 43 | 1080p, 2160p |
| RX 9070 XT | 4 | 0.1.12 to source e693271 | 0.94x | 60 | 49 | 720p, 1080p, 1440p |
| RTX 3050 Laptop | 3 | 0.1.7 to 0.1.18 |  | 34 | 30 | 720p, 1080p |
| RTX 4070 SUPER | 3 | 0.1.6 to 0.1.25 | 1.00x | 54 | 21 | 1440p, 2160p |
| RX 5700 XT | 3 | 0.1.16 to 0.1.23 | 0.73x | 60 | 41 |  |
| RX 9060 XT | 3 | 0.1.23 to 0.1.26-dirty | 1.00x | 60 | 53 | 1080p |
| RTX 2070 SUPER | 2 | 0.1.8 to 0.1.23 | 0.98x | 44 | 51 | 540p, 1440p |
| RTX 3070 | 2 | 0.1.21 to 0.1.23 | 0.97x | 39 | 35 | 900p, 1080p |
| RTX 5060 Laptop | 2 | 0.1.20 to 0.1.21 | 0.98x | 55 | 35 | 1080p |
| RTX 5070 Ti | 2 | 0.1.21 to 0.1.23 | 0.99x | 60 | 47 | 2160p |
| RX 6700 XT | 2 | 0.1.23 to source 0081969 | 1.00x | 59 |  | 1440p |
| GTX 1050 Ti | 1 | pre-release |  | 22 |  | 1080p |
| GTX 1650 | 1 | 0.1.18 | 0.84x | 15 | 6 | 720p |
| Intel Arc B390 | 1 | 0.1.13 | 0.81x | 24 | 19 | 1080p |
| Quadro P1000 | 1 | 0.1.13 | 0.98x | 22 | 11 | 720p |
| RTX 2070 | 1 | 0.1.19 | 0.97x | 30 | 26 | 1080p |
| RTX 2080 | 1 | 0.1.25 |  | 27 | 6 | 1080p |
| RTX 3050 Ti Laptop | 1 | 0.1.13 |  | 46 | 36 | 1080p |
| RTX 3080 | 1 | 0.1.23 | 0.99x |  |  | 1440p |
| RTX 3090 | 1 | source 3a028ed |  | 58 |  | 1080p |
| RTX 4060 Laptop | 1 | 0.1.23 | 1.00x | 30 | 28 | 1080p |
| RTX 4070 | 1 | 0.1.23 | 1.00x | 36 | 28 | 1440p |
| RTX 4070 Laptop | 1 | 0.1.26 |  | 34 | 29 | 1440p |
| RTX 5060 | 1 | 0.1.12 | 0.86x | 57 | 43 | 0p |
| RTX 5070 Laptop | 1 | 0.1.18 | 0.98x | 54 | 34 | 1080p |
| RTX 5080 Laptop | 1 | 0.1.17 | 0.87x | 60 | 58 | 2160p |
| RX 5500 XT | 1 | 0.1.8 |  | 18 |  | 1080p |
| RX 6800 XT | 1 | 0.1.21 | 1.00x | 60 | 55 | 0p |
| RX 6800M | 1 | 0.1.10 |  | 57 | 29 | 1080p |
| RX 7900 XTX | 1 | 0.1.8 |  | 60 |  | 2160p |
| Radeon 660M | 1 | pre-release |  | 30 |  | 720p |
| Radeon 780M Graphics | 1 | 0.1.23 | 0.67x | 24 | 8 | 720p |
| Steam Deck | 1 | 0.1.16 | 0.99x | 29 | 20 | 720p |
<!-- [[[end]]] -->

## RecompLauncher reviews

Players who launch the game from [RecompLauncher](https://recomplauncher.com) can review it after playing ("How did it
run?"), often with their `mkw.log`. Only aggregates are published here (the logs stay with the maintainers): per
release and per GPU, the reviews and the share that reported a problem, and over the game logs with figures the same
figures as above. The speed is the race speed, or in logs older than 0.1.12 (which do not mark the race) that of the
whole session, menus included, which pulls it towards 1.00x. About 40 % of the attached logs are the setup's or cut
short and carry no figures. A GPU needs 3 game logs to be listed; `Radeon Graphics` is AMD's integrated graphics,
whatever the model. The data: [performance-recomplauncher.tsv](performance-recomplauncher.tsv).

### By release

<!-- [[[cog import perf_runs; perf_runs.emit_rl(cog, "version") ]]] -->
| Version | Reviews | With problems | Game logs | Speed (median) | Logs below 0.98x | FPS mean (median) | 1% low (median) |
|---|---|---|---|---|---|---|---|
| 0.1.7 | 29 | 66 % | 9 | 0.96x | 89 % | 54 | 16 |
| 0.1.8 | 32 | 66 % | 13 | 0.96x | 69 % | 54 | 22 |
| 0.1.9 | 46 | 46 % | 8 | 0.94x | 75 % | 28 | 17 |
| 0.1.10 | 31 | 39 % | 3 | 0.99x | 0 % | 60 | 43 |
| 0.1.11 | 132 | 23 % | 23 | 0.95x | 74 % | 51 | 30 |
| 0.1.12 | 83 | 20 % | 8 | 0.96x | 60 % | 40 | 29 |
| 0.1.13 | 129 | 18 % | 20 | 1.00x | 29 % | 59 | 35 |
| 0.1.14 | 28 | 21 % | 6 | 0.99x | 40 % | 58 | 38 |
| 0.1.15 | 77 | 13 % | 7 | 0.96x | 67 % | 48 | 31 |
| 0.1.16 | 92 | 20 % | 12 | 0.96x | 60 % | 49 | 21 |
| 0.1.17 | 92 | 20 % | 15 | 0.98x | 50 % | 56 | 28 |
| 0.1.18 | 325 | 22 % | 57 | 0.97x | 50 % | 51 | 30 |
| 0.1.19 | 92 | 18 % | 21 | 0.97x | 60 % | 48 | 29 |
| 0.1.20 | 135 | 15 % | 29 | 0.98x | 37 % | 56 | 31 |
| 0.1.21 | 116 | 16 % | 33 | 0.98x | 25 % | 57 | 40 |
| 0.1.22 | 67 | 18 % | 17 | 1.00x | 21 % | 59 | 39 |
| 0.1.23 | 412 | 11 % | 93 | 0.99x | 38 % | 58 | 30 |
| 0.1.24 | 88 | 24 % | 24 | 0.98x | 42 % | 57 | 31 |
| 0.1.25 | 339 | 13 % | 82 | 0.99x | 36 % | 57 | 37 |
| 0.1.26 | 124 | 9 % | 27 | 0.98x | 46 % | 58 | 38 |
<!-- [[[end]]] -->

### By GPU

<!-- [[[cog import perf_runs; perf_runs.emit_rl(cog, "gpu") ]]] -->
| GPU | Reviews | With problems | Game logs | Speed (median) | Logs below 0.98x | FPS mean (median) | 1% low (median) |
|---|---|---|---|---|---|---|---|
| RTX 3060 | 140 | 16 % | 31 | 0.98x | 35 % | 55 | 28 |
| RTX 5070 | 108 | 12 % | 16 | 0.99x | 29 % | 59 | 48 |
| RX 9070 XT | 100 | 24 % | 21 | 0.98x | 39 % | 59 | 49 |
| RTX 5070 Ti | 86 | 7 % | 11 | 1.00x | 11 % | 60 | 55 |
| RTX 3070 | 79 | 20 % | 14 | 0.97x | 73 % | 51 | 34 |
| RTX 4060 | 73 | 18 % | 12 | 0.97x | 50 % | 56 | 37 |
| RTX 5060 | 70 | 14 % | 11 | 0.98x | 40 % | 38 | 21 |
| RTX 5080 | 68 | 9 % | 12 | 1.00x | 0 % | 60 | 55 |
| RTX 5060 Ti | 67 | 18 % | 14 | 0.99x | 42 % | 60 | 50 |
| RTX 3060 Ti | 63 | 24 % | 19 | 0.96x | 64 % | 56 | 30 |
| RX 9060 XT | 62 | 16 % | 13 | 1.00x | 25 % | 60 | 42 |
| RTX 3080 | 58 | 12 % | 8 | 0.97x | 57 % | 57 | 51 |
| Radeon Graphics | 57 | 37 % | 12 | 0.91x | 88 % | 28 | 6 |
| RTX 4070 | 49 | 12 % | 13 | 1.00x | 9 % | 60 | 42 |
| RTX 4070 SUPER | 46 | 26 % | 12 | 0.96x | 67 % | 59 | 43 |
| RTX 4060 Ti | 44 | 14 % | 9 | 0.97x | 56 % | 56 | 26 |
| RX 6600 | 41 | 34 % | 12 | 0.97x | 58 % | 53 | 22 |
| RX 7600 | 40 | 15 % | 10 | 0.97x | 50 % | 51 | 28 |
| RTX 4090 | 38 | 13 % | 9 | 1.00x | 12 % | 60 | 48 |
| RTX 3070 Ti | 35 | 20 % | 10 | 0.99x | 33 % | 60 | 44 |
| RTX 2060 | 34 | 26 % | 4 | 0.93x | 75 % | 44 | 24 |
| RTX 3050 Laptop | 34 | 29 % | 10 | 0.97x | 70 % | 41 | 23 |
| RTX 5090 | 33 | 9 % | 6 | 1.00x | 0 % | 60 | 55 |
| RX 7800 XT | 31 | 3 % | 5 | 0.99x | 20 % | 60 | 49 |
| RTX 4070 Ti | 29 | 7 % | 3 | 1.00x | 0 % | 60 | 41 |
| RTX 4070 Ti SUPER | 29 | 0 % | 8 | 1.00x | 0 % | 60 | 44 |
| RX 6700 XT | 29 | 21 % | 8 | 0.96x | 62 % | 51 | 29 |
| GTX 1660 SUPER | 28 | 29 % | 5 | 0.93x | 100 % | 47 | 27 |
| RTX 3080 Ti | 27 | 7 % | 5 | 1.00x | 25 % | 60 | 54 |
| RTX 4080 SUPER | 26 | 8 % | 7 | 1.00x | 0 % | 60 | 51 |
| RTX 2060 SUPER | 25 | 4 % | 7 | 0.99x | 33 % | 55 | 40 |
| RTX 3050 | 24 | 12 % | 4 | 0.98x | 33 % | 36 | 23 |
| RX 7900 XTX | 24 | 8 % | 5 | 0.99x | 25 % | 58 | 40 |
| RTX 3060 Laptop | 23 | 39 % | 11 | 0.95x | 75 % | 47 | 24 |
| RTX 4070 Laptop | 22 | 18 % | 5 | 0.99x | 25 % | 55 | 30 |
| GTX 1650 | 21 | 43 % | 7 | 0.95x | 86 % | 27 | 12 |
| Radeon 890M Graphics | 18 | 11 % | 3 | 0.90x | 100 % | 50 | 41 |
| RX 580 2048SP | 15 | 53 % | 8 | 0.96x | 57 % | 30 | 20 |
| RX 6750 XT | 15 | 20 % | 5 | 0.97x | 50 % | 56 | 40 |
| RX 7900 XT | 15 | 0 % | 3 | 1.00x | 0 % | 60 | 56 |
| RTX 5070 Ti Laptop | 14 | 0 % | 3 | 0.99x | 0 % | 60 | 42 |
| GTX 1660 | 12 | 33 % | 3 | 0.84x | 100 % | 28 | 9 |
| RX 6650 XT | 10 | 20 % | 3 | 0.96x | 67 % | 47 | 22 |
| GTX 1060 | 9 | 56 % | 3 | 0.99x | 33 % | 26 | 15 |
| RTX 2080 SUPER | 9 | 56 % | 5 | 0.97x | 60 % | 45 | 26 |
| RTX 5060 Laptop | 9 | 44 % | 4 | 0.97x | 50 % | 53 | 31 |
| RX 5700 XT | 9 | 22 % | 3 | 0.98x | 50 % | 27 | 16 |
| RTX 3070 Laptop | 8 | 12 % | 3 | 0.99x | 33 % | 58 | 29 |
| RTX 5050 | 7 | 14 % | 3 | 0.97x | 67 % | 59 | 31 |
| RX 6600 XT | 7 | 14 % | 3 | 0.97x | 100 % | 55 | 30 |
| RX 6800 | 6 | 33 % | 3 | 0.92x | 100 % | 60 | 48 |
| Steam Deck | 5 | 100 % | 5 | 0.88x | 50 % | 33 | 15 |
| RX 570 Series | 4 | 75 % | 3 | 0.89x | 100 % | 30 | 14 |
| Intel Arc B580 Graphics | 3 | 67 % | 3 | 1.00x | 0 % | 39 | 19 |
<!-- [[[end]]] -->
