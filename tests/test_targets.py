from __future__ import annotations

from datetime import date

import pytest

from omron_bp_report.models import Patient
from omron_bp_report.targets import TargetPosition, TargetRange, resolve_target


@pytest.mark.parametrize(
    ("birth", "on", "age"),
    [
        (date(1950, 5, 14), date(2026, 5, 13), 75),
        (date(1950, 5, 14), date(2026, 5, 14), 76),
        (date(1946, 1, 16), date(2026, 1, 16), 80),
        (date(1946, 1, 17), date(2026, 1, 16), 79),
    ],
)
def test_age_on(birth, on, age):
    assert Patient(birth_date=birth).age_on(on) == age


@pytest.mark.parametrize(
    ("age", "source", "sys_range"),
    [
        (45, "esh2023_18_64", (120, 129)),
        (64, "esh2023_18_64", (120, 129)),
        (65, "esh2023_65_79", (130, 139)),
        (79, "esh2023_65_79", (130, 139)),
        (80, "esh2023_80_plus", (140, 150)),
        (93, "esh2023_80_plus", (140, 150)),
    ],
)
def test_auto_presets(age, source, sys_range):
    target, issues = resolve_target("auto", age, {})
    assert target.source == source
    assert (target.systolic_min, target.systolic_max) == sys_range
    assert (target.diastolic_min, target.diastolic_max) == (70, 79)
    assert issues == []


def test_auto_with_override():
    target, _ = resolve_target("auto", 70, {"systolic_max": 135, "diastolic_min": None})
    assert (target.systolic_min, target.systolic_max) == (130, 135)
    assert target.diastolic_min == 70
    assert target.source == "esh2023_65_79_modified"


def test_auto_without_age_warns():
    target, issues = resolve_target("auto", None, {})
    assert target.source == "esh2023_18_64"
    assert [i.code for i in issues] == ["target_without_age"]


def test_custom_mode_only_uses_given_values():
    target, _ = resolve_target("custom", 70, {"systolic_max": 140, "diastolic_max": 90})
    assert target == TargetRange(None, 140, None, 90, "custom")


def test_position():
    target = TargetRange(130, 139, 70, 79, "esh2023_65_79")
    assert target.position(135, 75) is TargetPosition.WITHIN
    assert target.position(140, 75) is TargetPosition.ABOVE
    assert target.position(125, 80) is TargetPosition.ABOVE
    assert target.position(125, 75) is TargetPosition.BELOW
    assert target.position(135, 65) is TargetPosition.BELOW
