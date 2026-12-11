from __future__ import annotations

import re
import string
from datetime import date, datetime
from pathlib import Path

import pytest

from omron_bp_report.analysis import DEFAULT_PERIODS
from omron_bp_report.classification import BUILTIN_SCHEMES
from omron_bp_report.errors import AppError
from omron_bp_report.i18n import LANGUAGES, Translator, load_locale

SOURCE = Path(__file__).parents[1] / "src" / "omron_bp_report"


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_all_languages_have_the_same_keys():
    reference = load_locale("en")
    for language in LANGUAGES:
        texts = load_locale(language)
        assert set(texts) == set(reference), language


def test_placeholders_match_between_languages():
    reference = load_locale("en")
    for language in LANGUAGES:
        texts = load_locale(language)
        for key, value in reference.items():
            if key in ("format.date", "format.date_short"):
                continue  # date patterns may use different parts (e.g. {mon} vs {month})
            if isinstance(value, str):
                assert _placeholders(texts[key]) == _placeholders(value), (language, key)
            else:
                assert len(texts[key]) == len(value), (language, key)


def _codes(pattern: str) -> set[str]:
    found: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        found |= set(re.findall(pattern, path.read_text(encoding="utf-8")))
    return found


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_error_and_warning_code_is_translated(language):
    tr = Translator(language)
    errors = _codes(r'AppError\(\s*"(\w+)"')
    warnings = _codes(r'Issue\(\s*"(\w+)"')
    types = _codes(r'expected="(\w+)"')
    assert errors and warnings and types
    assert [c for c in errors if not tr.has(f"error.{c}")] == []
    assert [c for c in warnings if not tr.has(f"warning.{c}")] == []
    assert [t for t in types if not tr.has(f"type.{t}")] == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_builtin_labels_are_translated(language):
    tr = Translator(language)
    for scheme in BUILTIN_SCHEMES.values():
        assert tr.has(f"scheme.{scheme.key}")
        assert tr.has(f"reference.{scheme.key}")
        for category in scheme.categories:
            assert tr.has(f"category.{scheme.key}.{category.key}"), (scheme.key, category.key)
    for period in DEFAULT_PERIODS:
        assert tr.has(f"period.{period.key}")


def test_english_formats():
    tr = Translator("en")
    assert tr.date(date(2026, 1, 16)) == "16 Jan 2026"
    assert tr.date_short(date(2026, 3, 2)) == "2 Mar"
    assert tr.datetime(datetime(2026, 1, 16, 7, 5)) == "16 Jan 2026 07:05"
    assert tr.number(79.25, 1) == "79.3"
    assert tr.percent(33.333) == "33%"
    assert tr.weekday_short(4) == "Fri"


def test_slovak_formats():
    tr = Translator("sk")
    assert tr.date(date(2026, 1, 16)) == "16. 1. 2026"
    assert tr.date_short(date(2026, 3, 2)) == "2. 3."
    assert tr.number(79.25, 1) == "79,3"
    assert tr.percent(8.33, 1) == "8,3 %"
    assert tr.weekday(6) == "Nedeľa"
    assert tr.category(BUILTIN_SCHEMES["esh2023"], BUILTIN_SCHEMES["esh2023"].get("grade1")) == (
        "Hypertenzia 1. stupňa"
    )


def test_missing_key_returns_key():
    assert Translator("en").t("no.such.key") == "no.such.key"


def test_unknown_language():
    with pytest.raises(AppError):
        Translator("de")
