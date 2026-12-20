"""MKW_REPLAY_PAR_COST in runtime/gfx/vk/exec/vk_exec_par.c, cut from the real source with the replay chunks' state
given by hand: the walk cuts a chunk by what its draws cost in the previous submission of the same size, as well as by
its draw count (a race submission's draws do not cost alike: 0.15 to 0.29 us an op, the long chunk ready last):

- cost_learn spreads each chunk's recording time evenly over its draws, chunk 0 from where the serial head ended,
  into 32-draw buckets (a quarter of each new value once a bucket has one).
- cost_find picks the profile within a quarter of the submission's draws, the closest; none for a size it has not seen,
  and learning a new size empties the least recently used profile.
- cost_begin caps a chunk at the predicted cost of the chunks over the threads and one (for submissions of 2200 draws
  or more, tightened to total / ((threads + 1) * 2.6) with a 1.2 ms floor), with buckets never recorded counted at the
  profile's mean; off with the switch off, without a profile, or when no chunk of the draw rule could reach the cap
  (then the walk adds nothing up).
- cost_due cuts where a chunk's predicted cost reaches the cap: cuts close together where draws cost much, far apart
  where they cost little, none at all with the switch off; its prediction error is counted against the recorded time.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par_cost.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "defs.inc"

#define RT_KNOB_ON(mode) ((mode) == 2 ? ab : (mode) == 3 ? !ab : (mode))
static int ab;
typedef struct { int d0; uint64_t ns; double pred0; } Chunk;
static struct {
    int cost, cost_now, cost_slot, threads, nch, plan_draws, head_at, chunk_draws, inpass_one;
    double cost_run, cost_cap;
    float cost_mean;
    uint64_t n_costsub, n_costcut, n_costidle, subs;
    double cost_err_ns, cost_meas_ns;
    struct { int draws; uint64_t used; float ns[COST_NB]; } cost_prof[COST_SLOTS];
    Chunk ch[64];
} P;

#include "cost.inc"

// A submission of 1000 draws, the head's first 200, recorded in three chunks: 1000 ns a draw, `dear`, 1000.
static void learn_three(uint64_t dear) {
    P.nch = 3, P.plan_draws = 1000, P.head_at = 200, P.subs++;
    P.ch[0] = (Chunk){0, 200 * 1000, 0};    // d0 0: chunk 0 starts where the head ended (head_at)
    P.ch[1] = (Chunk){400, 400 * dear, 0};
    P.ch[2] = (Chunk){800, 200 * 1000, 0};
    cost_learn();
}

// The walk over draws from..to-1 of a submission of `draws`: prints the draws where cost_due cuts.
static void walk(int draws, int from, int to) {
    cost_begin(draws, from);
    printf("now %d cap %.0f mean %.0f:", P.cost_now, P.cost_cap, P.cost_mean);
    P.nch = 1, P.ch[0].pred0 = P.cost_run;
    for (int d = from; d < to; d++) {
        if (P.cost_now) P.cost_run += cost_at(d);
        if (cost_due()) printf(" %d", d + 1), P.ch[P.nch++].pred0 = P.cost_run;
    }
    printf("\n");
}

int main(int argc, char **argv) {
    (void)argc;
    P.threads = 5, P.chunk_draws = 384, P.inpass_one = 1;
    if (!strcmp(argv[1], "learn")) {
        learn_three(4000);
        const float *ns = P.cost_prof[0].ns;
        printf("draws %d: b0 %.0f b6 %.0f b7 %.0f b11 %.0f b12 %.0f b13 %.0f b24 %.0f b25 %.0f b31 %.0f b32 %.0f\n",
               P.cost_prof[0].draws, ns[0], ns[6], ns[7], ns[11], ns[12], ns[13], ns[24], ns[25], ns[31], ns[32]);
        learn_three(2000);   // the dear chunk at half its cost: a quarter of the way there
        printf("again: b13 %.0f b20 %.0f\n", ns[13], ns[20]);
    }
    if (!strcmp(argv[1], "find")) {
        learn_three(4000);
        printf("800 %d 799 %d 1333 %d 1334 %d\n", cost_find(800, 0), cost_find(799, 0), cost_find(1333, 0),
               cost_find(1334, 0));
        P.subs = 10;
        int s = cost_find(3000, 1);   // a new size: an empty profile, not the one in use
        printf("new %d draws %d b13 %.0f; the old one %d\n", s, P.cost_prof[s].draws, P.cost_prof[s].ns[13],
               cost_find(1000, 0));
    }
    if (!strcmp(argv[1], "walk")) {
        P.cost = 1;
        learn_three(4000);
        walk(1000, 200, 1000);
        P.cost = 0;
        walk(1000, 200, 1000);
        P.cost = 2, ab = 0;   // "ab": by cost in the B blocks only
        walk(1000, 200, 1000);
        ab = 1;
        walk(1000, 200, 1000);
        P.cost = 1;
        walk(1400, 200, 1000);   // a size without a profile
        walk(1100, 200, 1100);   // past the profile's draws: its mean
        P.threads = 0;           // the cap is the whole: no chunk of the draw rule can reach it
        walk(1000, 200, 1000);
        printf("idle %llu\n", (unsigned long long)P.n_costidle);
    }
    if (!strcmp(argv[1], "err")) {
        P.cost = 1;
        learn_three(4000);
        cost_begin(1000, 200);
        // the walk's predictions where the chunks were recorded: exact for chunk 0, chunk 1 recorded at half of it
        P.ch[0].pred0 = 0, P.ch[1].pred0 = 200 * 1000 + 16 * 3000, P.ch[2].pred0 = 0;   // (made up: only the sum counts)
        P.nch = 2, P.plan_draws = 1000, P.head_at = 200, P.cost_run = 400000;
        P.ch[0].d0 = 0, P.ch[0].ns = 248000, P.ch[1].d0 = 400, P.ch[1].ns = 76000;
        cost_learn();
        printf("err %.0f meas %.0f\n", P.cost_err_ns, P.cost_meas_ns);
    }
    if (!strcmp(argv[1], "cap")) {
        P.cost = 1;
        // High per-draw cost (10 us/draw): 2199 keeps total / 6; 2200 tightens to total / (6 * 2.6) (> 1.2 ms floor)
        P.nch = 1, P.plan_draws = 2200, P.head_at = 0, P.subs++;
        P.ch[0] = (Chunk){0, 2200ull * 10000, 0};
        cost_learn();
        cost_begin(2199, 0);
        printf("2199_hi now %d cap %.0f\n", P.cost_now, P.cost_cap);
        cost_begin(2200, 0);
        printf("2200_hi now %d cap %.0f\n", P.cost_now, P.cost_cap);
        // Lower per-draw cost (5 us/draw): 2199 keeps total / 6; 2200 hits the 1.2 ms floor
        memset(P.cost_prof, 0, sizeof P.cost_prof);
        P.nch = 1, P.plan_draws = 2200, P.head_at = 0, P.subs++;
        P.ch[0] = (Chunk){0, 2200ull * 5000, 0};
        cost_learn();
        cost_begin(2199, 0);
        printf("2199_lo now %d cap %.0f\n", P.cost_now, P.cost_cap);
        cost_begin(2200, 0);
        printf("2200_lo now %d cap %.0f\n", P.cost_now, P.cost_cap);
    }
    return 0;
}
"""


def run(tmp_path: Path, what: str) -> str:
    cuts = {
        "defs.inc": srccut.between(SOURCE, "#define COST_CB", "\n\ntypedef struct {") + "\n",
        "cost.inc": "\n".join(
            srccut.function(SOURCE, head)
            for head in (
                "static int cost_find(",
                "static double cost_at(",
                "static double cost_bucket(",
                "static void cost_begin(int draws, int from) {",
                "static int cost_due(",
                "static void cost_learn(",
            )
        ),
    }
    exe = srccut.build(tmp_path, HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe, what)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_learn_spreads_each_chunk_over_its_draws(tmp_path: Path) -> None:
    out = run(tmp_path, "learn").splitlines()
    # the head's buckets (draws 0-191) stay empty; bucket 6 (192-223) gets chunk 0's value from its draw 200; bucket 12
    # (384-415) has chunk 0 then chunk 1, a quarter of the way: 1000 + (4000 - 1000) / 4; bucket 25 (800-831) only
    # chunk 2's; past the submission nothing
    assert out[0] == "draws 1000: b0 0 b6 1000 b7 1000 b11 1000 b12 1750 b13 4000 b24 4000 b25 1000 b31 1000 b32 0"
    # chunk 1 again at 2000 a draw: 4000 + (2000 - 4000) / 4
    assert out[1] == "again: b13 3500 b20 3500"


def test_find_keeps_a_profile_per_size(tmp_path: Path) -> None:
    out = run(tmp_path, "find").splitlines()
    # the 1000-draw profile serves submissions it is within a quarter of: 800 to 1333 draws
    assert out[0] == "800 0 799 -1 1333 0 1334 -1"
    assert out[1] == "new 1 draws 0 b13 0; the old one 0"


def test_walk_cuts_where_draws_cost_much(tmp_path: Path) -> None:
    out = run(tmp_path, "walk").splitlines()
    # predicted over draws 200-999: 184 * 1000 + 32 * 1750 + 384 * 4000 + 200 * 1000 = 1,976,000 ns; the cap is a
    # sixth (5 threads and one): 329,333; the mean of the 26 buckets recorded (62,750 / 26) fills the others
    cap = "cap 329333 mean 2413"
    assert out[0].startswith(f"now 1 {cap}:")
    cuts = [int(x) for x in out[0].split(":")[1].split()]
    # chunk 0 takes the cheap draws and the first 23 dear ones (240,000 + 23 * 4000 = 332,000); then a cut every 83
    # dear draws (332,000); the last chunk, 29 dear draws and the 200 cheap ones (316,000), stays whole
    assert cuts == [439, 522, 605, 688, 771]
    assert out[1] == f"now 0 {cap}:"  # switch off: no cut by cost (the cap and mean printed are the last ones)
    assert out[2] == f"now 0 {cap}:"  # "ab" in an A block
    assert out[3] == out[0]  # "ab" in a B block: by cost
    assert out[4] == f"now 0 {cap}:"  # 1400 draws: no profile within a quarter of them
    # 1100 draws: draws 1000-1023 in bucket 31, 1024-1099 at the mean: 1,976,000 + 24,000 + 76 * 2413.46 = 2,183,423;
    # a sixth of it is 363,904
    assert out[5].startswith("now 1 cap 363904 mean 2413:")
    # no thread but the replay's: the cap is the whole 1,976,000, and the dearest 13 buckets (a 384-draw chunk starting
    # inside a bucket) are predicted at 56,000 + 12 * 128,000 = 1,592,000: idle, the walk adds nothing up
    assert out[6] == "now 0 cap 1976000 mean 2413:"
    assert out[7] == "idle 1"


def test_prediction_error_is_counted(tmp_path: Path) -> None:
    out = run(tmp_path, "err").splitlines()
    # chunk 0 predicted 248,000 and recorded 248,000; chunk 1 predicted 400,000 - 248,000 = 152,000, recorded 76,000
    assert out[0] == "err 76000 meas 324000"


def test_large_submission_tightens_cap_with_floor(tmp_path: Path) -> None:
    out = run(tmp_path, "cap").splitlines()
    # 5 threads + 1 = 6: below 2200 draws keeps total / 6; >= 2200 tightens to max(total / (6 * 2.6), 1.2e6)
    assert out == [
        "2199_hi now 1 cap 3665000",
        "2200_hi now 1 cap 1410256",
        "2199_lo now 1 cap 1832500",
        "2200_lo now 1 cap 1200000",
    ]
