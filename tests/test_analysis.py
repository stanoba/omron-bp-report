from __future__ import annotations

import statistics
from datetime import date, datetime, time

import pytest

from omron_bp_report.analysis import (
    Period,
    analyze,
    arrhythmia,
    compare_events,
    describe,
    dose_bands,
    dose_position,
    is_low,
    pulse_bands,
    round_half_up,
    treatment_parts,
    variability,
)
from omron_bp_report.classification import ESH_2023
from omron_bp_report.models import Event, Limits, Reading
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


def _at(day: int, hour: int, systolic: int, **flags) -> Reading:
    return Reading(datetime(2026, 3, day, hour), systolic, 80, 70, **flags)


def test_compare_events_windows():
    readings = [_at(day, 8, 120 + day) for day in range(1, 21)]
    events = [
        Event(date(2026, 3, 10), "medication change"),
        Event(date(2026, 3, 13), "a cold", time(12, 0)),
        Event(date(2026, 3, 13), "same moment", time(12, 0)),
    ]
    first, second, third = compare_events(readings, events, 7, date(2026, 3, 1), date(2026, 3, 20))

    # 7 days before the event; after it up to the next event (13 March 12:00).
    assert first.number == 1
    assert (first.before.start, first.before.end) == (datetime(2026, 3, 3), datetime(2026, 3, 10))
    assert first.before.stats.count == 7
    assert first.before.stats.systolic.mean == 126  # 3 to 9 March
    assert (first.after.start.date(), first.after.last_day) == (
        date(2026, 3, 10),
        date(2026, 3, 13),
    )
    assert first.after.stats.count == 4  # 10 to 13 March at 8:00
    assert first.after.day_count == 4

    # Back to the event before it; forward to the end of the report period.
    assert second.before.start == datetime(2026, 3, 10)
    assert second.after.end == datetime(2026, 3, 20, 12)
    assert second.after.stats.count == 7  # 14 to 20 March
    # Another event at the same moment does not cut the windows.
    assert (third.before, third.after) == (second.before, second.after)


def test_compare_events_at_the_edges_of_the_period():
    readings = [_at(day, 8, 130) for day in range(2, 6)]
    events = [Event(date(2026, 3, 2), "first day"), Event(date(2026, 3, 9), "after the readings")]
    first, last = compare_events(readings, events, 7, date(2026, 3, 2), date(2026, 3, 9))
    assert first.before.stats.count == 0
    assert first.before.start == first.before.end  # the period starts with the event
    assert first.after.stats.count == 4
    assert last.after.end == datetime(2026, 3, 10)
    assert last.after.stats.count == 0
    assert last.after.stats.systolic is None


def test_arrhythmia():
    readings = [
        _at(1, 8, 130, possible_afib=True),
        _at(1, 20, 140, possible_afib=True, irregular_heartbeat=True),
        _at(2, 8, 120, irregular_heartbeat=True),
        _at(3, 8, 125),
        _at(4, 8, 128),
    ]
    result = arrhythmia(readings)
    assert (result.afib.count, result.afib_days) == (2, 1)
    assert result.afib.systolic.mean == 135
    assert (result.irregular_heartbeat.count, result.irregular_heartbeat_days) == (2, 2)
    assert result.neither.count == 2
    assert result.day_count == 4
    none = arrhythmia([_at(1, 8, 120)])
    assert (none.afib.count, none.afib.pulse) == (0, None)


def _with_pulse(day: int, pulse: int | None) -> Reading:
    return Reading(datetime(2026, 3, day, 8), 125, 80, pulse)


def test_pulse_bands():
    readings = [_with_pulse(d, p) for d, p in enumerate((55, 60, 80, 81, 100, 101, None), 1)]
    bands = pulse_bands(readings, 60, 100)
    assert [(b.low, b.high) for b in bands] == [(None, 59), (60, 80), (81, 100), (101, None)]
    assert [b.stats.count for b in bands] == [1, 2, 2, 1]
    assert [b.day_count for b in bands] == [1, 2, 2, 1]
    # Limits that do not have 80/min between them: no band above 80.
    bands = pulse_bands(readings, 50, 75)
    assert [(b.low, b.high) for b in bands] == [(None, 49), (50, 75), (76, None)]
    assert [b.stats.count for b in bands] == [0, 2, 4]


def test_variability(sample_csv):
    readings = load_readings([sample_csv]).readings
    target, _ = resolve_target("auto", 75, {})
    analysis = analyze(readings, ESH_2023, target)
    result = variability(analysis)
    summary = analysis.summary
    assert result.systolic_cv == pytest.approx(100 * summary.systolic.sd / summary.systolic.mean)
    daily = [stats.systolic.mean for _, stats in analysis.days]
    assert result.daily_systolic_sd == pytest.approx(statistics.stdev(daily))
    assert result.morning[0].key == "morning" and result.evening[0].key == "evening"
    assert result.high_pulse_pressure == sum(r.pulse_pressure >= 60 for r in readings)


def test_variability_of_few_days():
    readings = [Reading(datetime(2026, 3, day, 20), 140, 80, 70) for day in (1, 2)]
    target, _ = resolve_target("auto", 75, {})
    result = variability(analyze(readings, ESH_2023, target))
    assert result.daily_systolic_sd is None  # fewer than 3 days
    assert result.systolic_cv == 0  # equal values
    assert result.morning is None  # no morning readings
    assert result.evening is not None
    single = variability(analyze(readings[:1], ESH_2023, target))
    assert single.systolic_cv is None  # no SD of one reading


def _spans(times):
    return [(b.band, b.start // 60, b.end // 60) for b in dose_bands(times)]


def test_dose_bands():
    # One dose: 3 h before it, then 0–2, 2–4, 4–8 and 8 h or more after it.
    assert _spans([time(9)]) == [(0, -3, 0), (1, 0, 2), (2, 2, 4), (3, 4, 8), (4, 8, 21)]
    # Several: the bands after a dose end at the next one, the window before a dose is at
    # most half of the time since the dose before (in whole hours).
    assert _spans([time(18), time(9), time(15)]) == [
        (0, -3, 0),  # 06:00–09:00
        (1, 0, 2),
        (2, 2, 3),  # until the window before 15:00
        (0, -3, 0),  # 12:00–15:00
        (1, 0, 2),  # 15:00–17:00
        (0, -1, 0),  # 17:00–18:00
        (1, 0, 2),
        (2, 2, 4),
        (3, 4, 8),
        (4, 8, 12),  # 02:00–06:00
    ]
    # Doses an hour apart: no window before the second one.
    assert _spans([time(8), time(9)]) == [
        (0, -3, 0),  # 05:00–08:00
        (1, 0, 1),  # until 09:00
        (1, 0, 2),
        (2, 2, 4),
        (3, 4, 8),
        (4, 8, 20),  # until 05:00
    ]


@pytest.mark.parametrize(
    ("at", "times", "position"),
    [
        (time(9, 23), [time(9)], (1, 23)),
        (time(8, 22), [time(9)], (0, -38)),
        (time(6, 0), [time(9)], (0, -180)),
        (time(5, 59), [time(9)], (4, 20 * 60 + 59)),  # since the dose of the day before
        (time(9, 0), [time(9)], (1, 0)),
        (time(13, 0), [time(9), time(15), time(18)], (3, -120)),
        (time(17, 30), [time(9), time(15), time(18)], (5, -30)),
        (time(3, 0), [time(9), time(15), time(18)], (9, 540)),
        (time(1, 0), [time(23)], (2, 120)),  # past midnight: 2–4 h after 23:00
    ],
)
def test_dose_position(at, times, position):
    assert dose_position(at, dose_bands(times)) == position


def test_is_low():
    limits = Limits(low_systolic=90, low_diastolic=70)
    assert not is_low(Reading(datetime(2026, 3, 1, 9), 120, 70), limits)
    assert is_low(Reading(datetime(2026, 3, 1, 9), 120, 69), limits)
    assert is_low(Reading(datetime(2026, 3, 1, 9), 89, 75), limits)


def test_treatment_parts():
    readings = [
        Reading(datetime(2026, 3, 1, 8), 130, 80),  # before the medicine at 9:00
        Reading(datetime(2026, 3, 1, 10), 110, 62),  # 1 h after
        Reading(datetime(2026, 3, 2, 9, 30), 105, 58),  # at the event: after it
        Reading(datetime(2026, 3, 2, 19), 140, 82),  # 10 h after
    ]
    events = [
        Event(date(2026, 3, 2), "dose changed", time(9, 30)),
        Event(date(2026, 3, 2), "same moment", time(9, 30)),
        Event(date(2026, 3, 9), "after the readings"),
    ]
    limits = Limits(low_diastolic=65)
    first, second = treatment_parts(readings, events, limits, [time(9)], [])
    assert first.events == () and len(first.readings) == 2
    assert [(g.key, g.stats.count, g.low) for g in first.groups] == [(0, 1, 0), (1, 1, 1)]
    assert second.events == (0, 1)
    assert [(g.key, g.low) for g in second.groups] == [(1, 1), (4, 0)]
    # Without medicine times, by the time-of-day periods; a reading outside them is left out.
    periods = [Period("day", 6 * 60, 18 * 60)]
    (part,) = treatment_parts(readings, [], limits, [], periods)
    assert [(g.key, g.stats.count) for g in part.groups] == [(0, 3)]
    assert treatment_parts([], events, limits, [], periods) == []
