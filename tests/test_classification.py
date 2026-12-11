from __future__ import annotations

import pytest

from omron_bp_report.classification import (
    AHA_2017,
    ESC_2024,
    ESH_2023,
    Category,
    get_scheme,
)
from omron_bp_report.errors import AppError


@pytest.mark.parametrize(
    ("sys_", "dia", "expected"),
    [
        # The synthetic readings of tests/conftest.py SMALL_ROWS
        (122, 68, "normal"),
        (116, 71, "optimal"),
        (127, 70, "normal"),
        (147, 92, "grade1"),
        (135, 82, "high_normal"),
        (136, 86, "high_normal"),
        # Band boundaries
        (119, 79, "optimal"),
        (119, 80, "normal"),
        (129, 84, "normal"),
        (130, 70, "high_normal"),
        (110, 85, "high_normal"),
        (139, 89, "high_normal"),
        (120, 90, "grade1"),
        (159, 99, "grade1"),
        (160, 95, "grade2"),
        (150, 100, "grade2"),
        (180, 100, "grade3"),
        (130, 110, "grade3"),
        # Isolated systolic hypertension: sys >= 140 and dia < 90
        (140, 89, "isolated_systolic"),
        (185, 80, "isolated_systolic"),
        (140, 90, "grade1"),
    ],
)
def test_esh2023(sys_, dia, expected):
    assert ESH_2023.classify(sys_, dia).key == expected


@pytest.mark.parametrize(
    ("sys_", "dia", "expected"),
    [
        (119, 69, "non_elevated"),
        (119, 70, "elevated"),
        (120, 60, "elevated"),
        (139, 89, "elevated"),
        (140, 60, "hypertension"),
        (110, 90, "hypertension"),
    ],
)
def test_esc2024(sys_, dia, expected):
    assert ESC_2024.classify(sys_, dia).key == expected


@pytest.mark.parametrize(
    ("sys_", "dia", "expected"),
    [
        (119, 79, "normal"),
        (125, 79, "elevated"),
        (125, 80, "stage1"),
        (135, 70, "stage1"),
        (139, 89, "stage1"),
        (140, 70, "stage2"),
        (120, 90, "stage2"),
        (180, 120, "stage2"),
        (181, 100, "crisis"),
        (150, 121, "crisis"),
    ],
)
def test_aha2017(sys_, dia, expected):
    assert AHA_2017.classify(sys_, dia).key == expected


def test_range_text_esh():
    texts = {c.key: ESH_2023.range_text(c) for c in ESH_2023.categories}
    assert texts["optimal"].systolic == "<120"
    assert texts["optimal"].joiner == "and"
    assert texts["optimal"].diastolic == "<80"
    assert (texts["normal"].systolic, texts["normal"].joiner, texts["normal"].diastolic) == (
        "120–129",
        "and_or",
        "80–84",
    )
    assert (texts["grade3"].systolic, texts["grade3"].diastolic) == ("≥180", "≥110")
    ish = texts["isolated_systolic"]
    assert (ish.systolic, ish.joiner, ish.diastolic) == ("≥140", "and", "<90")


def test_range_text_aha_elevated_is_systolic_only():
    text = AHA_2017.range_text(AHA_2017.get("elevated"))
    assert (text.systolic, text.joiner, text.diastolic) == ("120–129", "and", "<80")
    stage2 = AHA_2017.range_text(AHA_2017.get("stage2"))
    assert (stage2.systolic, stage2.diastolic) == ("140–180", "90–120")


def test_text_color_contrast():
    assert ESH_2023.get("high_normal").text_color == "#000000"
    assert ESH_2023.get("grade2").text_color == "#FFFFFF"


def test_get_scheme():
    assert get_scheme("esh2023") is ESH_2023
    custom = (Category("ok", "#00A06B", 0, 0), Category("high", "#C81E1E", 150, 95))
    scheme = get_scheme("custom", custom)
    assert scheme.classify(149, 94).key == "ok"
    assert scheme.classify(150, 60).key == "high"
    with pytest.raises(AppError):
        get_scheme("custom")
    with pytest.raises(AppError):
        get_scheme("who1999")


@pytest.mark.parametrize(
    ("scheme", "first_raised", "raised_from"),
    [
        (ESH_2023, "high_normal", (130, 85)),
        (ESC_2024, "elevated", (120, 70)),
        (AHA_2017, "elevated", (120, 80)),
    ],
)
def test_values_above_normal(scheme, first_raised, raised_from):
    assert scheme.first_raised.key == first_raised
    assert scheme.raised_from == raised_from


def test_custom_scheme_values_above_normal():
    custom = get_scheme(
        "custom", (Category("ok", "#00A06B", 0, 0), Category("high", "#C81E1E", 150, 95))
    )
    assert custom.first_raised.key == "high"
    assert custom.raised_from == (150, 95)
    single = get_scheme("custom", (Category("all", "#00A06B", 0, 0),))
    assert single.first_raised is None
    assert single.raised_from == (None, None)
