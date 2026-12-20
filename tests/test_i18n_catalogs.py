"""Every translatable string must be translated in the 10 catalogs, with the same placeholders.

The list of source strings comes from tools/extract_strings.py (tr()/N_() literals and the
labels/descriptions of the metric catalog), so adding a string without translating it fails here.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from systrail.i18n import LANGUAGES, LOCALES_DIR

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("extract_strings", ROOT / "tools" / "extract_strings.py")
extract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(extract)  # type: ignore[union-attr]

SOURCES = extract.source_strings()
CODES = [code for code in LANGUAGES if code != "en"]
PLACEHOLDER = re.compile(r"\{\w+\}")


def test_one_catalog_per_language():
    assert sorted(p.stem for p in LOCALES_DIR.glob("*.json")) == sorted(CODES)


@pytest.mark.parametrize("code", CODES)
def test_catalog_is_complete_and_consistent(code):
    data = json.loads((LOCALES_DIR / f"{code}.json").read_text(encoding="utf-8"))
    assert data["language"] == LANGUAGES[code]
    messages = data["messages"]
    missing = [s for s in SOURCES if not messages.get(s, "").strip()]
    assert not missing, f"{code}: {len(missing)} untranslated, e.g. {missing[:3]}"
    obsolete = [k for k in messages if k not in SOURCES]
    assert not obsolete, f"{code}: obsolete keys {obsolete[:3]} (run tools/extract_strings.py --sync)"
    for key, value in messages.items():
        assert sorted(PLACEHOLDER.findall(key)) == sorted(PLACEHOLDER.findall(value)), (code, key)


@pytest.mark.parametrize("code", CODES)
def test_translations_format_without_errors(code):
    from systrail.i18n import Translator
    t = Translator(LOCALES_DIR, code)
    for source in SOURCES:
        names = {n[1:-1]: "X" for n in PLACEHOLDER.findall(source)}
        assert "{" not in t.tr(source, **names) or not names, (code, source)


def test_extractor_finds_metric_labels_and_ui_strings():
    assert "CPU usage" in SOURCES and "Settings…" in SOURCES and len(SOURCES) > 300
