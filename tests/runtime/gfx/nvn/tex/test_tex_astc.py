"""What the compute decoder's 8x8 program looks up (runtime/gfx/nvn/tex/tex_astc.c astc_shader_tables), read with the
shader's own functions (runtime/shaders/texture/astc_decode.comp value8, window: cut and built as C) and compared with
the CPU decoder's:

- every value of a sequence of 1 to 64 values, in every quantization a block's weights or colours can have, from random
  bits: a value of a group cut short does not read the bits past the sequence's end.
- the grid and quantization of all 2048 block modes, 0 for the ones an 8x8 block cannot have; the finest quantization
  2 to 18 colour values fit in.

The whole decoder is compared bit for bit on a GPU by --probe-astc; this needs none.

Usage: uv run pytest tests/runtime/gfx/nvn/tex/test_tex_astc.py
"""

from __future__ import annotations

from pathlib import Path
import re

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/tex/tex_astc.c"
SHADER = ROOT / "runtime/shaders/texture/astc_decode.comp"

HARNESS = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "size.inc"
#include "cpu.inc"

typedef uint32_t uint;
typedef struct { uint x, y, z, w; } uvec4;
static uint tab[ASTC_TAB_SIZE / 4];
#define uint(v) ((uint32_t)(v))
#define int(v) ((int32_t)(v))
#include "shader.inc"

static uint64_t seed = 88172645463325252ull;
static uint64_t rnd64(void) { seed ^= seed << 13, seed ^= seed >> 7, seed ^= seed << 17; return seed; }

int main(void) {
    astc_shader_tables((uint8_t *)tab);
    int values = 0, modes = 0, colours = 0;
    for (int kind = 0; kind < 2; kind++)   // weights QUANT_2-QUANT_32, colours QUANT_6-QUANT_256
        for (int q = kind ? QUANT_6 : 0; q <= (kind ? QUANT_256 : 11); q++)
            for (int n = 1; n <= (kind ? 18 : 64); n++)
                for (int t = 0; t < 8; t++) {
                    int bits = ise_bitcount(n, q), pos = kind ? (t & 1 ? 17 : 29) : 0;
                    if (pos + bits > 128) continue;
                    Bits128 b = {rnd64(), rnd64()};
                    uvec4 v = {(uint)b.lo, (uint)(b.lo >> 32), (uint)b.hi, (uint)(b.hi >> 32)};
                    uint8_t raw[64];
                    ise_decode(&b, pos, n, q, raw);
                    uint s = seq_word(q, kind ? (q < QUANT_256 ? TAB_CUNQ + cunq_off[q - QUANT_6] : 0) : TAB_WUNQ + wunq_off[q]);
                    for (int i = 0; i < n; i++, values++) {
                        uint want = kind ? (q < QUANT_256 ? cunq_data[cunq_off[q - QUANT_6] + raw[i]] : raw[i])
                                         : wunq_data[wunq_off[q] + raw[i]];
                        uint got = value8(v, pos, n, s, i);
                        if (got != want) return printf("quant %d, %d values, value %d: %u, not %u\n", q, n, i, got, want), 1;
                    }
                }
    for (uint m = 0; m < 2048; m++) {
        BlockMode bm;
        int ok = (m & 0x1FF) != 0x1FC && block_mode_2d(m, 8, 8, &bm);
        uint M = tab[MODES + 2 * m], W = tab[MODES + 2 * m + 1];
        if (!ok && M) return printf("mode %u is not one of 8x8\n", m), 1;
        if (!ok) continue;
        modes++;
        if ((int)(M & 15) != bm.wx || (int)(M >> 4 & 15) != bm.wy || (int)(M >> 8 & 1) != bm.dual ||
            (int)(M >> 9) != bm.wbits || W != seq_word(bm.quant, TAB_WUNQ + wunq_off[bm.quant]))
            return printf("mode %u: %#x %#x\n", m, M, W), 1;
    }
    for (int n = 2; n <= 18; n += 2)
        for (int bits = 0; bits < 128; bits++) {
            int q = QUANT_256;
            while (q >= 0 && ise_bitcount(n, q) > bits) q--;
            uint want = q < QUANT_6 ? 0 : seq_word(q, q < QUANT_256 ? TAB_CUNQ + cunq_off[q - QUANT_6] : 0);
            if (tab[CQ + (uint)(n / 2) * 128 + (uint)bits] != want) return printf("%d values in %d bits\n", n, bits), 1;
            colours++;
        }
    printf("%d %d %d\n", values, modes, colours);
    return 0;
}
"""


def test_the_shader_reads_what_the_cpu_decoder_does(tmp_path: Path) -> None:
    shader = srccut.between(SHADER, "const uint TRITS", "shared uint s_w[84]")
    names = re.search(r"const uint (TRITS = .*?);", shader)
    assert names
    shader = "enum { " + names[1].replace("u", "") + " };\n"
    shader += srccut.function(SHADER, "uint tab_byte(") + srccut.function(SHADER, "uint low(")
    shader += srccut.function(SHADER, "uint window(") + srccut.function(SHADER, "uint value8(")
    size = re.search(r"enum \{ ASTC_TAB_SIZE = \d+ \};", (ROOT / "runtime/gfx/nvn/tex/tex.h").read_text())
    assert size
    cpu = srccut.between(SOURCE, "static const uint8_t q_bits[21]", "static uint32_t hash52(")
    cpu += SOURCE.read_text().split("// ---- the compute decoder's tables", 1)[1].split("\n", 1)[1]
    exe = srccut.build(tmp_path, HARNESS, {"size.inc": size[0], "cpu.inc": cpu, "shader.inc": shader})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
    values, modes, colours = map(int, r.stdout.split())
    assert values > 40_000 and modes > 500 and colours == 9 * 128
