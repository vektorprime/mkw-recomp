# Help wanted: the game logic at any frame rate

Mario Kart World runs its logic in fixed steps of 1/60 s. To play at 120, 144 or any rate with the logic itself at
that rate (not generated frames), every place where the game counts steps instead of time has to follow the rate.
The step constants (1/60 and 60) already do; what is left is code with no time in it, for example:

- a **frame timer**: a field +1 every step, and something happens when it reaches 150. At 60 Hz that is 2.5 s; at
  120 Hz it would be 1.25 s. The fix makes the +1 count 60 Hz frames (0 or 1 per step).
- a **smoothing** `x += (t - x) * 0.1` or a **decay** `v *= 0.95` once per step: at 120 Hz it converges twice as fast.
  The fix derives the factor from the rate.

Our tools found about 2 000 candidate sites in version 1.9.0. Each one needs a person (or their AI agent) to read the
function and say what it is. The sites are split into batches of 30 to 130 in [190/](190/README.md), with the state
of each one. Every batch is independent; there are no assignments.

## How to help

1. Pick a batch from [190/README.md](190/README.md): an **open** one first, or one already read to give a second
   reading (where two readings disagree, the maintainers look again).
2. Read each site and give it a verdict (below). Write your reading as `190/<batch>.<your GitHub login>.tsv`.
3. Check its form: `uv run tools/analisis/bin/frames_batches.py --check`. If you have the game, also check it against
   the binary: `MKW_GAME=<your 1.9.0 dump> uv run tools/analisis/bin/frames_merge.py --version 190 <your file>`
   (prints what it would merge and every row it refuses, with why).
4. Regenerate the batch table so it lists your reading (`uv run cog -r -I tools/analisis/bin
   docs/logic-hz/190/README.md`; the pre-commit's docs check asks for it) and open a pull request with that file and
   the table, one batch per pull request. If another reading lands first, the maintainers regenerate the table when
   merging: no need to rebase. Say whether an AI assistant did the reading
   (that is fine; you answer for the result). The maintainers merge the verdicts into
   `recomp/logic-frames-190.tsv`, from which the build makes the patches, and you are credited in the release notes.

## What you need

- Your own dump of the game, version 1.9.0 (`exefs/main`). No game code goes in the repository or in a pull request:
  only addresses, verdicts and short notes.
- The repository's tools (`uv sync`), Ghidra for pseudo-C (`decomp.py`), and the binary database:
  `uv run tools/analisis/bin/bindb.py --exefs <dump>/exefs --out build/bindb-190.sqlite`.
- The tools ([tools/analisis/bin](../../tools/analisis/bin/README.md)), each with `--db build/bindb-190.sqlite` and
  `MKW_GAME=<dump>` set once (the folder that holds `exefs/`):
  `decomp.py main+0xFUNC --out <dir>` (pseudo-C of a function, its callers and callees in the header),
  `disasm.py main+0xSITE --count 40` (the instructions around a site), `fields.py` (who reads or writes a field
  elsewhere) and `q.py` (callers, callees, strings).

## The batch files

`<batch>.in.tsv` has one site per row: `site` (the instruction), `form`, `function`, `value`, `field` (the offset the
site reads or writes) and `census` (how often the function ran in a 60 Hz race of menus and 120 s of Grand Prix:
`step` about once a frame, `xN` several times a frame, `sometimes` in under half of the frames, `never` not at all).

| Form | What the scan found | Look for |
|---|---|---|
| `tick` | a field +1 with a compare nearby; `value` is the literal compared | a frame timer |
| `count` | a field +1 or -1 stored back, no compare nearby | most are not time (list ends, cursors, reference counts); a timer among them is compared or reset in another function: look for the field's readers before calling it OUT |
| `countdown` | load, `subs #1`, a branch, store: a counter that stops at 0 | most are cooldown timers; decide by what the field is and who sets it |
| `lerp` | a float constant used as `x += (t - x) * k`; `value` is what the scan took as k | the scan is loose: check that it is a smoothing and that this is the constant's instruction |

For a function that does not run every step (`sometimes`, `never`), first decide whether the site runs once per step
while its feature is active (an item effect, a battle or menu scene, a cutscene: classify it) or once per event or
load (OUT).

## Verdicts

Write a tab-separated file with the header `site	verdict	const_site	kind	value	note` and one row per input site.
`const_site`, `kind` and `value` only for LERP, DECAY and SCALE, otherwise `-`.

| Verdict | When |
|---|---|
| `TICK` | a frame timer: +1 or -1 of a time measured in steps. Only when the site is an `add`/`sub` of 1 (or a `csinc`); if the counting instruction is elsewhere, add that site as its own row with `EXTRA` in the note |
| `LERP` / `DECAY` / `SCALE` | a per-step smoothing factor k, a decay factor f, or an amount added per step. `const_site` is the instruction that makes the constant (`fmov`, an `ldr` from data: `load`, `movz`, or `imm` for an instruction's immediate), with its `kind` and `value` |
| `SCALE2` | an acceleration added each step to a velocity that is itself per step (`v += a; x += v`): it goes as (60/N)², with the same columns as SCALE |
| `DATA` | as above, but the factor comes from a parameter table, a field or the stack; say where |
| `KEEP` | counts steps but must stay per step: simulation substeps, physics whose step already follows the rate, a network or replay frame counter (LAN and ghosts stay at 60) |
| `OUT` | not time: a loop index, a count of items or references, a state index, a cursor, a one-shot event counter |
| `UNSURE` | you cannot tell after reading; say exactly what is missing |

The `note` (English, about 200 characters) says what the field is and the evidence, with pseudo-C line or instruction
addresses (`f_7000abc000.c:120`, `cmp w8, #0x96 at 0x34cfc8`) and, for a timer, the function that compares it. For each
TICK add `test: eq` or `test: order` (is the threshold tested with `==`/`!=`/`cbz`, or with `>=`/`<`) and, for `eq`,
`repeats: no` if reaching it changes state (a reset, a flag) so that two steps at the same value do not fire twice,
else `repeats: yes`. Examples are in the readings already in [190/](190/README.md).

A site is a row, a function is read once: group the sites of the same function. About 2-4 minutes of reading per
function is a good budget; UNSURE with what is missing is better than a guess.
