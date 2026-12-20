"""catalog.py fill: a translator's "UI_ID<TAB>text" lines set their entries in a .po and clear the fuzzy mark; an
unknown id, an empty text or one whose printf conversions differ from the English's is refused (exit 1) and the
rest still go in.

Usage: uv run pytest tests
"""

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/i18n"))
import catalog  # noqa: E402


@pytest.fixture
def es(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copy(catalog.po_path("es"), tmp_path / "es.po")
    monkeypatch.setattr(catalog, "I18N", tmp_path)
    return tmp_path


def entry(ctx: str) -> catalog.Entry:
    return next(e for e in catalog.parse(catalog.po_path("es"))[1] if e.ctx == ctx)


def a_format_entry() -> tuple[str, str]:
    """An id whose English has a %s or %d, and that English."""
    _, pot = catalog.parse(catalog.POT)
    e = next(e for e in pot if "%s" in e.msgid or "%d" in e.msgid)
    return e.ctx, e.msgid


def test_fill_sets_the_entry_and_clears_fuzzy(es: Path) -> None:
    ctx, english = a_format_entry()
    (es / "t.tsv").write_text(f'{ctx}\tx "{english}" y\n', encoding="utf-8")
    catalog.fill("es", es / "t.tsv")
    e = entry(ctx)
    assert (e.msgstr, e.fuzzy) == (f'x \\"{english}\\" y', False)


def test_fill_refuses_another_printf_and_an_unknown_id(es: Path) -> None:
    ctx, english = a_format_entry()
    before = entry(ctx).msgstr
    (es / "t.tsv").write_text(f"{ctx}\t{english} %d %d\nUI_NO_SUCH_ID\tx\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        catalog.fill("es", es / "t.tsv")
    assert entry(ctx).msgstr == before
