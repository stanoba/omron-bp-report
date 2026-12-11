from __future__ import annotations

from datetime import date, datetime, time

from omron_bp_report.classification import ESH_2023
from omron_bp_report.models import Event, MeasurementKind, Reading
from omron_bp_report.report.pdf import _EventRow, _with_events


def _reading(day: int, hour: int) -> Reading:
    return Reading(
        timestamp=datetime(2026, 3, day, hour, 0),
        systolic=125,
        diastolic=80,
        pulse=70,
        kind=MeasurementKind.SINGLE,
    )


def test_events_come_before_the_first_reading_of_their_day():
    category = ESH_2023.categories[0]
    readings = [(_reading(2, 8), category), (_reading(2, 20), category), (_reading(4, 8), category)]
    events = [
        Event(date(2026, 3, 1), "before the first reading"),
        Event(date(2026, 3, 2), "first day"),
        Event(date(2026, 3, 3), "a day without readings"),
        Event(date(2026, 3, 5), "after the last reading"),
    ]

    items = _with_events(readings, events)

    def label(item):
        if isinstance(item, _EventRow):
            return f"event {item.number}"
        return item[0].timestamp.strftime("%d %H")

    assert [label(item) for item in items] == [
        "event 1",
        "event 2",
        "02 08",
        "02 20",
        "event 3",
        "04 08",
        "event 4",
    ]


def test_events_with_a_time_go_between_the_readings():
    category = ESH_2023.categories[0]
    readings = [
        (_reading(2, 8), category),
        (_reading(2, 13), category),
        (_reading(2, 20), category),
    ]
    events = [
        Event(date(2026, 3, 2), "start of the day"),
        Event(date(2026, 3, 2), "at the time of a reading", time(13, 0)),
        Event(date(2026, 3, 2), "afternoon", time(14, 30)),
        Event(date(2026, 3, 2), "late evening", time(22, 0)),
    ]

    items = _with_events(readings, events)

    def label(item):
        if isinstance(item, _EventRow):
            return f"event {item.number}"
        return item[0].timestamp.strftime("%d %H")

    assert [label(item) for item in items] == [
        "event 1",
        "02 08",
        "event 2",
        "02 13",
        "event 3",
        "02 20",
        "event 4",
    ]


def test_no_events_keeps_the_readings():
    category = ESH_2023.categories[0]
    readings = [(_reading(2, 8), category), (_reading(3, 8), category)]
    assert _with_events(readings, []) == readings
