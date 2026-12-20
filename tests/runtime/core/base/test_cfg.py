"""The one table of runtime/core/base/cfg.c (`rows[]`) holds each key once, in the shapes the runtime reads.

Why: the key list, the ini sections and the menu's settings were three tables in one file, and two PRs that each added
a key met in all three (60 rebases analysed 21/11/2026: 56% stopped at a conflict). HDR once sat in the menu's table
but not in the list of known keys, so `HDR = off` written by the menu was dropped at the next start with "unknown key
'HDR'" (#168, 13/11/2026); one table makes that impossible, and this test keeps it one table.

Usage: uv run pytest tests/runtime/core/base/test_cfg.py
"""

import re
from pathlib import Path

SRC = (Path(__file__).resolve().parents[4] / "runtime/core/base/cfg.c").read_text()
BODY = SRC[SRC.index("rows[] = {") : SRC.index("\n};", SRC.index("rows[] = {"))]
ROW = re.compile(r'^\s*(S|KS|K)\("([A-Z0-9_]+)"', re.M)


def test_each_key_has_one_row() -> None:
    keys = [m.group(2) for m in ROW.finditer(BODY)]
    assert len(keys) > 200, "the table was not found"
    dup = sorted({k for k in keys if keys.count(k) > 1})
    assert not dup, f"keys with more than one row in cfg.c: {dup}"


def test_rows_are_one_per_line() -> None:
    """A second row on a line would bring back the conflicts one-per-line avoids."""
    for line in BODY.splitlines():
        code = line.split("//")[0]
        assert len(re.findall(r"\b(?:S|KS|K)\(\"", code)) <= 1, f"two rows on one line: {line.strip()}"


def test_key_only_rows_stay_in_order() -> None:
    """K rows are alphabetical so two additions land in different places."""
    ks = [m.group(2) for m in ROW.finditer(BODY) if m.group(1) == "K"]
    assert ks == sorted(ks), "K rows out of alphabetical order: " + str([a for a, b in zip(ks, sorted(ks)) if a != b][:3])


READ = re.compile(
    r'\b(?:cfg_get|cfg_value|cfg_bool|cfg_int|cfg_int_in|cfg_double|knob_ms|env_u32)\("MKW_([A-Z0-9_]+)"'
    r'|\brt_knob\w*\("([A-Z0-9_]+)"'
)


def test_each_name_the_runtime_reads_has_a_row() -> None:
    """An mkw.ini key outside the table is logged as "not one of the settings' keys", so a name the runtime reads
    without a row looked ignored to the player while it was applied (#637 REPLAY_PAR, #1213 PASS_HAZARDS: 269 names
    had no row on 18/12/2026)."""
    root = Path(__file__).resolve().parents[4] / "runtime"
    keys = {m.group(2) for m in ROW.finditer(BODY)}
    read = set()
    for f in root.rglob("*.c*"):
        if "probes" in f.parts:
            continue
        for m in READ.finditer(f.read_text(errors="replace")):
            read.add(m.group(1) or m.group(2))
    missing = sorted(read - keys)
    assert not missing, f"names read by the runtime with no row in cfg.c rows[] (add a K row): {missing[:10]}"
