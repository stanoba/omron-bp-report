from __future__ import annotations

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from fpdf.enums import CellBordersLayout

from omron_bp_report.analysis import Stat, analyze
from omron_bp_report.classification import AHA_2017, ESH_2023, Category, get_scheme
from omron_bp_report.i18n import Translator
from omron_bp_report.models import Event, Limits, MeasurementKind, Patient, Reading
from omron_bp_report.parser import filter_by_date, load_readings
from omron_bp_report.report.pdf import (
    ANALYSIS_CHART_HEIGHT_IN,
    ANALYSIS_CHART_MIN_IN,
    BOLD,
    MM_PER_IN,
    ReportContext,
    _analysis,
    _analysis_overflow,
    _bold_note,
    _EventRow,
    _line_on_new_day,
    _mean_range,
    _ReportPDF,
    _value_styles,
    _with_events,
)
from omron_bp_report.targets import resolve_target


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


def _context(scheme=ESH_2023, limits=None):
    return SimpleNamespace(analysis=SimpleNamespace(scheme=scheme), limits=limits or Limits())


@pytest.mark.parametrize(
    ("values", "bold"),
    [
        ((126, 67, 71), (False, False, False)),
        ((133, 79, 77), (True, False, False)),  # high normal by the systolic value
        ((155, 83, 68), (True, False, False)),  # isolated systolic hypertension
        ((129, 85, 60), (False, True, False)),
        ((89, 59, 59), (True, True, True)),  # low pressure, slow pulse
        ((120, 70, 101), (False, False, True)),
        ((120, 70, None), (False, False, False)),
    ],
)
def test_values_out_of_range_are_bold(values, bold):
    styles = _value_styles(_context(), *values)
    assert tuple(style is BOLD for style in styles) == bold


def test_bold_limits_follow_scheme_and_config():
    # AHA: elevated from 120 systolic, stage 1 from 80 diastolic.
    assert _value_styles(_context(AHA_2017), 120, 80, 70) == (BOLD, BOLD, None)
    # A lower pulse limit, for example with beta blockers.
    assert _value_styles(_context(limits=Limits(pulse_min=50)), 120, 70, 55)[2] is None


@pytest.mark.parametrize("language", ["en", "sk"])
def test_bold_note(language):
    single = get_scheme("custom", (Category("all", "#00A06B", 0, 0),))
    tr = Translator(language)
    for scheme in (ESH_2023, single):
        pdf = _ReportPDF(tr, "", "")
        pdf.add_page()
        _bold_note(pdf, _context(scheme), tr)
    text = tr.t(
        "pdf.note.bold",
        systolic=130,
        diastolic=85,
        category="x",
        scheme="y",
        low_systolic=90,
        low_diastolic=60,
        pulse_min=60,
        pulse_max=100,
    )
    assert "130" in text and "85" in text and "60–100" in text


def _analysis_context(sample_csv, days: int) -> ReportContext:
    readings = load_readings([sample_csv]).readings
    last = readings[-1].day
    readings = filter_by_date(readings, last - timedelta(days=days - 1))
    target, _ = resolve_target("auto", 75, {})
    return ReportContext(
        analysis=analyze(readings, ESH_2023, target),
        patient=Patient(),
        age=75,
        devices=[],
        period_start=readings[0].day,
        period_end=last,
    )


def test_analysis_page_keeps_a_short_overflow_together(sample_csv):
    """A few rows of daily averages over the page: the charts get lower so they fit."""
    tr = Translator("en")
    # About how many mm lower the two charts can get (placed a little wider than drawn).
    room_mm = (ANALYSIS_CHART_HEIGHT_IN - ANALYSIS_CHART_MIN_IN) * MM_PER_IN
    kept = continued = False
    for days in range(1, 15):
        ctx = _analysis_context(sample_csv, days)
        overflow = _analysis_overflow(ctx, tr, ANALYSIS_CHART_HEIGHT_IN)
        pdf = _ReportPDF(tr, "", "")
        _analysis(pdf, ctx, tr)
        if overflow < room_mm * 0.95:
            assert pdf.page_no() == 1, days
            kept = kept or overflow > 0
        elif overflow > room_mm * 1.05:
            assert pdf.page_no() == 2, days
            continued = True
    # The sample covers both: a short overflow kept on one page, a long table continued.
    assert kept and continued


def test_mean_range_bold_mean():
    tr = Translator("sk")
    stat = Stat(n=8, min=122, max=152, mean=133.4, sd=4.0)
    assert _mean_range(tr, stat) == "133 (122–152)"
    assert _mean_range(tr, stat, lambda v: v >= 130) == "**133** (122–152)"
    assert _mean_range(tr, stat, lambda v: v >= 135) == "133 (122–152)"
    assert _mean_range(tr, None, lambda v: True) == "—"


def test_line_between_days():
    pdf = _ReportPDF(Translator("en"), "", "")
    pdf.add_page()
    pdf.set_font("DejaVu", "", 8)
    with pdf.table(borders_layout="NONE", first_row_as_headings=False) as table:
        rows = [table.row(["a", "b"]) for _ in range(4)]
        days = [date(2026, 12, 4), date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 5)]
        previous = None
        for row, day in zip(rows, days, strict=True):
            previous = _line_on_new_day(row, day, previous)
    borders = [{cell.border for cell in row.cells} for row in rows]
    top = {CellBordersLayout.TOP}
    assert [b == top for b in borders] == [False, False, True, False]
