from __future__ import annotations

from datetime import date, time

import pytest

from omron_bp_report.analysis import Period, analyze, describe, round_half_up
from omron_bp_report.classification import ESH_2023
from omron_bp_report.parser import load_readings
from omron_bp_report.targets import TargetPosition, resolve_target
from tests.conftest import SMALL_ROWS


@pytest.fixture
def small_analysis(write_csv):
    readings = load_readings([write_csv(SMALL_ROWS)]).readings
    target, _ = resolve_target("auto", 45, {})
    return analyze(readings, ESH_2023, target)


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [(66.5, 0, 67), (128.5, 0, 129), (66.49, 0, 66), (129.1667, 0, 129), (79.25, 1, 79.3)],
)
def test_round_half_up(value, digits, expected):
    assert round_half_up(value, digits) == expected


def test_describe():
    stat = describe([120, None, 130, 140])
    assert (stat.n, stat.min, stat.max, stat.mean) == (3, 120, 140, 130)
    assert stat.sd == pytest.approx(10.0)
    assert describe([None]) is None
    assert describe([125]).sd is None


def test_summary_matches_omron_style_counting(small_analysis):
    summary = small_analysis.summary
    assert summary.count == 6
    assert summary.day_count == 1
    # (136 + 135 + 147 + 127 + 116 + 122) / 6 = 130.5 -> 131 (half-up, round() gives 130)
    # (86 + 82 + 92 + 70 + 71 + 68) / 6 = 78.2 -> 78
    assert (summary.mean_systolic, summary.mean_diastolic) == (131, 78)
    assert summary.mean_category.key == "high_normal"
    assert summary.afib == 3
    assert summary.irregular_heartbeat == 0
    assert summary.above_home == 3  # 136/86, 135/82 and 147/92
    assert summary.pulse_pressure.min == 45


def test_category_distribution(small_analysis):
    counts = {category.key: count for category, count in small_analysis.categories}
    assert counts == {
        "optimal": 1,
        "normal": 2,
        "high_normal": 2,
        "grade1": 1,
        "grade2": 0,
        "grade3": 0,
        "isolated_systolic": 0,
    }
    assert small_analysis.percent(2) == pytest.approx(100 / 3)


def test_target_positions(small_analysis):
    target = small_analysis.summary.target
    assert target[TargetPosition.ABOVE] == 3  # 136/86, 135/82, 147/92
    assert target[TargetPosition.BELOW] == 2  # 116/71 (sys < 120), 122/68 (dia < 70)
    assert target[TargetPosition.WITHIN] == 1  # 127/70


def test_groups(small_analysis):
    periods = {period.key: stats for period, stats in small_analysis.periods}
    assert periods["afternoon"].count == 6
    assert periods["morning"].count == 0
    assert periods["morning"].systolic is None
    assert small_analysis.weekdays[4].count == 6  # 16 Jan 2026 is a Friday
    assert sum(s.count for s in small_analysis.weekdays) == 6
    assert [day for day, _ in small_analysis.days] == [date(2026, 1, 16)]


def test_period_wrapping_midnight():
    late = Period("late", 22 * 60, 6 * 60)
    assert late.contains(time(23, 0))
    assert late.contains(time(5, 59))
    assert not late.contains(time(6, 0))
    assert Period("evening", 18 * 60, 24 * 60).contains(time(23, 59))
    assert late.span == "22:00–06:00"


def test_sample_fixture(sample_csv):
    readings = load_readings([sample_csv]).readings
    target, _ = resolve_target("auto", 75, {})
    analysis = analyze(readings, ESH_2023, target)
    assert analysis.summary.count == 28
    assert analysis.summary.day_count == 14
    assert sum(count for _, count in analysis.categories) == 28
    assert len(analysis.reading_categories) == 28
