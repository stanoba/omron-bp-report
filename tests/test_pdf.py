from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fpdf.enums import CellBordersLayout

from omron_bp_report.analysis import Period, Stat, analyze, dose_bands
from omron_bp_report.classification import AHA_2017, ESH_2023, Category, get_scheme
from omron_bp_report.config import load_config
from omron_bp_report.i18n import Translator
from omron_bp_report.models import (
    Event,
    Limits,
    MeasurementKind,
    Medication,
    Patient,
    Reading,
)
from omron_bp_report.parser import filter_by_date, load_readings
from omron_bp_report.report.document import BOLD, MM_PER_IN, ReportPDF
from omron_bp_report.report.modules import (
    DAY_CHARTS,
    MODULES,
    NBSP,
    TIME_MODULES,
    Slot,
    _after_text,
    _band_label,
    _bold_note,
    _detections,
    _EventRow,
    _group_label,
    _line_on_new_day,
    _literal,
    _mean_range,
    _medication_text,
    _offset_text,
    _pressure_mean,
    _signed,
    _signed_number,
    _value_styles,
    _with_events,
)
from omron_bp_report.report.pdf import (
    ReportContext,
    _excess,
    _fit,
    _note_modules,
    _pages,
    _Plan,
    _render,
)
from omron_bp_report.report.templates import (
    BRIEF,
    FULL,
    MODULE_NAMES,
    NEW_PAGE,
    SECTION_MODULES,
    Template,
    without_sections,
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
        pdf = ReportPDF(tr, "", "")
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


# The analysis page of the full template, here on page 1 (under the title).
ANALYSIS = Template("analysis", SECTION_MODULES["analysis"])


def _analysis_context(sample_csv, days: int, template: Template = ANALYSIS) -> ReportContext:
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
        template=template,
    )


def test_analysis_page_keeps_a_short_overflow_together(sample_csv):
    """A few rows of daily averages over the page: the charts get lower so they fit."""
    tr = Translator("en")
    # About how many mm lower the two charts can get (placed a little wider than drawn).
    room_mm = (DAY_CHARTS.height_in - DAY_CHARTS.comfort_in) * MM_PER_IN
    kept = continued = False
    for days in range(1, 15):
        ctx = _analysis_context(sample_csv, days)
        plan = _Plan(ANALYSIS.modules, {"day_charts": DAY_CHARTS.height_in})
        overflow = _excess(ctx, tr, 0, plan, "time_of_day", {})
        pdf = ReportPDF(tr, "", "")
        _render(pdf, ctx, tr)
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
    pdf = ReportPDF(Translator("en"), "", "")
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


def test_template_pages():
    template = Template("t", (NEW_PAGE, "trend", NEW_PAGE, NEW_PAGE, "daily", "details", NEW_PAGE))
    # Empty page groups are left out: no page holds only the title.
    assert template.pages == (("trend",), ("daily", "details"))
    assert Template("t", ()).pages == ()
    assert all(key in MODULES for t in (FULL, BRIEF) for page in t.pages for key in page)


def test_sections_switch_modules_off():
    sections = {"summary": False, "charts": True, "analysis": False, "details": True}
    template = without_sections(FULL, sections)
    assert template.pages == (("trend", "categories"), ("details",))
    assert without_sections(FULL, dict.fromkeys(sections, True)) == FULL


def test_module_names_for_the_config():
    assert tuple(MODULES) == MODULE_NAMES


def test_subtitle():
    en, sk = Translator("en"), Translator("sk")
    assert BRIEF.subtitle_text(sk) == sk.t("report.brief")
    assert FULL.subtitle_text(en) == ""
    doctor = Template("doctor", ("trend",), subtitle={"en": "For the GP", "sk": "Pre lekára"})
    assert (doctor.subtitle_text(en), doctor.subtitle_text(sk)) == ("For the GP", "Pre lekára")
    assert Template("t", ("trend",), subtitle={"sk": "Len SK"}).subtitle_text(en) == "Len SK"


def test_note_on_bold_values_once_per_page_group():
    # The notes on page 1 explain it; the full template repeats it, the compact brief not.
    assert _note_modules(FULL, FULL.pages) == [None, None, "time_of_day", "details"]
    assert _note_modules(BRIEF, BRIEF.pages) == [None, None]
    custom = Template("t", ("trend", "categories", "daily", "details", NEW_PAGE, "weekdays"))
    assert _note_modules(custom, custom.pages) == ["daily", "weekdays"]
    compact = Template("t", custom.modules, compact=True)
    assert _note_modules(compact, compact.pages) == ["daily", None]


def test_time_modules_share_a_heading():
    page = ("trend", "time_of_day", "day_charts", "weekdays", "daily", "time_of_day")
    assert Slot(FULL, page, 3).run(TIME_MODULES) == (page[1:4], 2)
    assert Slot(FULL, page, 5).run(TIME_MODULES) == (("time_of_day",), 0)


@pytest.mark.parametrize(
    "modules",
    [
        ("daily", "trend", NEW_PAGE, "weekdays", "time_of_day", "details"),
        ("day_charts", "statistics", NEW_PAGE, "categories", "notes"),
        (NEW_PAGE, "classification"),
        ("before_after", "arrhythmia", NEW_PAGE, "patient"),
        ("variability", "pulse", "statistics", NEW_PAGE, "pulse"),
        ("low_pressure", "details", NEW_PAGE, "low_pressure"),
        (),
    ],
)
def test_custom_templates(sample_csv, modules):
    tr = Translator("sk")
    for compact in (False, True):
        ctx = _analysis_context(sample_csv, 14, Template("t", modules, compact=compact))
        pdf = ReportPDF(tr, "", "")
        _render(pdf, ctx, tr)
        assert pdf.page_no() >= len(ctx.template.pages)


def test_modules_with_nothing_to_show_are_left_out(sample_csv):
    template = Template("t", ("before_after", NEW_PAGE, "trend", "before_after"))
    ctx = _analysis_context(sample_csv, 14, template)
    assert _pages(ctx) == (("trend",),)
    ctx.events = [Event(date(2026, 3, 5), "medication change")]
    assert _pages(ctx) == (("before_after",), ("trend", "before_after"))


@pytest.mark.parametrize("language", ["en", "sk"])
def test_before_after_and_arrhythmia_render(sample_csv, language):
    tr = Translator(language)
    template = Template("t", ("before_after", "arrhythmia"))
    ctx = _analysis_context(sample_csv, 14, template)
    ctx.events = [
        Event(date(2026, 3, 2), "first day"),
        Event(date(2026, 3, 5), "medication change", time(14, 30)),
        Event(date(2026, 3, 15), "last day", time(23, 0)),
    ]
    ctx.show_truread_individual = True
    pdf = ReportPDF(tr, "", "")
    _render(pdf, ctx, tr)
    assert pdf.page_no() >= 1


def test_signed_change():
    assert [_signed(v) for v in (5, -8, 0)] == ["+5", "−8", "0"]


def test_detections_in_truread_measurements():
    tr = Translator("en")
    parts = [
        Reading(datetime(2026, 3, 1, 8, minute), 130, 80, 70, possible_afib=minute < 4)
        for minute in (0, 2, 4)
    ]
    average = Reading(
        datetime(2026, 3, 1, 8, 4),
        130,
        80,
        70,
        kind=MeasurementKind.AVERAGE,
        possible_afib=True,
        irregular_heartbeat=True,
        components=parts,
    )
    assert _detections(tr, average) == "AFib, Irregular heartbeat"
    assert _detections(tr, average, parts=True) == "AFib (2/3), Irregular heartbeat (0/3)"
    assert _detections(tr, parts[0], parts=True) == "AFib"


def test_pressure_mean_bold():
    stats = SimpleNamespace(
        systolic=Stat(n=2, min=130, max=140, mean=135, sd=None),
        diastolic=Stat(n=2, min=70, max=80, mean=75, sd=None),
    )
    assert _pressure_mean(_context(), stats) == "**135**/75"
    assert _pressure_mean(_context(), SimpleNamespace(systolic=None, diastolic=None)) == "—"


def test_band_label_and_signed_number():
    en, sk = Translator("en"), Translator("sk")
    assert [_band_label(en, low, high) for low, high in ((None, 59), (60, 80), (101, None))] == [
        "below 60",
        "60–80",
        "above 100",
    ]
    assert _band_label(sk, None, 49) == "pod 50"
    assert [_signed_number(en, v) for v in (3.45, -7.8, -0.04)] == ["+3.5", "−7.8", "0.0"]
    assert _signed_number(sk, -13.66) == "−13,7"


def test_pulse_module_needs_a_pulse():
    readings = [Reading(datetime(2026, 3, day, 8), 125, 80) for day in (1, 2, 3)]
    target, _ = resolve_target("auto", 75, {})
    ctx = ReportContext(
        analysis=analyze(readings, ESH_2023, target),
        patient=Patient(),
        age=75,
        devices=[],
        period_start=date(2026, 3, 1),
        period_end=date(2026, 3, 3),
        template=Template("t", ("pulse", "variability", "arrhythmia")),
    )
    assert _pages(ctx) == (("variability", "arrhythmia"),)
    tr = Translator("sk")
    pdf = ReportPDF(tr, "", "")
    _render(pdf, ctx, tr)  # without a pulse and with fewer than 3 days


@pytest.mark.parametrize(("name", "pages"), [("internist", 5), ("cardiologist", 3), ("gp", 2)])
@pytest.mark.parametrize("language", ["en", "sk"])
def test_templates_for_physicians(sample_csv, name, pages, language):
    """The templates of config.example.toml."""
    tr = Translator(language)
    template = load_config(Path(__file__).parents[1] / "config.example.toml")[0].template(name)
    ctx = _analysis_context(sample_csv, 14, template)
    ctx.events = [
        Event(date(2026, 3, 5), "medication change", time(14, 30)),
        Event(date(2026, 3, 11), "a cold"),
    ]
    pdf = ReportPDF(tr, "", "")
    _render(pdf, ctx, tr)
    assert pdf.page_no() == pages
    assert template.subtitle_text(tr)


def test_offset_and_group_labels():
    tr = Translator("sk")
    assert [_offset_text(m) for m in (23, -38, 0, 635)] == ["+0:23", "−0:38", "+0:00", "+10:35"]
    one = [time(9)]
    labels = [_group_label(tr, key, one, []) for key in range(5)]
    assert labels == [
        ("Pred liekom (3 h)", "06:00–09:00"),
        ("0–2 h po lieku", "09:00–11:00"),
        ("2–4 h po lieku", "11:00–13:00"),
        ("4–8 h po lieku", "13:00–17:00"),
        ("8 h a viac po lieku", "17:00–06:00"),
    ]
    three = [time(9), time(15), time(18)]
    assert [_group_label(tr, key, three, []) for key in (2, 3, 5, 9)] == [
        ("2–3 h po dávke o 09:00", "11:00–12:00"),
        ("Pred dávkou o 15:00", "12:00–15:00"),
        ("Pred dávkou o 18:00", "17:00–18:00"),
        ("8–12 h po dávke o 18:00", "02:00–06:00"),
    ]
    en = Translator("en")
    assert _group_label(en, 1, three, []) == ("0–2 h after the 09:00 dose", "09:00–11:00")
    assert _group_label(en, 2, [time(9, 30), time(15)], [])[0] == "2–3.5 h after the 09:30 dose"
    moment = datetime(2026, 3, 1, 14, 22)
    assert _after_text(dose_bands(three), moment) == "15:00 −0:38"
    assert _after_text(dose_bands([time(9)]), moment) == "+5:22"
    period = Period("morning", 6 * 60, 12 * 60)
    assert _group_label(Translator("en"), 0, [], [period]) == ("Morning", "06:00–12:00")


@pytest.mark.parametrize("language", ["en", "sk"])
@pytest.mark.parametrize("times", [(), (time(9),), (time(9), time(15), time(18))])
def test_low_pressure_renders(sample_csv, language, times):
    tr = Translator(language)
    ctx = _analysis_context(sample_csv, 14, Template("t", ("low_pressure",)))
    ctx.patient = Patient(medications=(Medication("A", times=times, blood_pressure=True),))
    ctx.limits = Limits(low_diastolic=82)  # some low readings in the sample
    ctx.show_truread_individual = True
    ctx.events = [Event(date(2026, 3, 5), "dose changed", time(14, 30))]
    pdf = ReportPDF(tr, "", "")
    _render(pdf, ctx, tr)
    assert pdf.page_no() >= 1


MEDICATIONS = (
    Medication("Levothyroxine 50 µg", None, (time(6, 30),)),
    Medication("Pantoprazole 40 mg", None, (time(6, 30),)),
    Medication("Ramipril 10 mg", None, (time(8),), blood_pressure=True),
    Medication("Amlodipine 5 mg", "1/2", (time(8),), blood_pressure=True),
    Medication("Metformin 1000 mg", None, (time(8), time(20))),
    Medication("Vitamin B12", None, (time(12),)),
    Medication("Atorvastatin 40 mg", None, (time(20),)),
    Medication("Magnesium 250 mg", "Mon, Wed, Fri", (time(20),)),
)  # 3 lines on the patient card, the most that page 1 holds


def test_medication_text():
    """By the time they are taken, times in bold, a line breaks only between medicines."""
    meds = (
        Medication("Ramipril 5 mg", times=(time(20), time(8))),
        Medication("Ibuprofen", "when needed"),
        Medication("Metoprolol 50 mg", "1/2", (time(8),)),
    )
    text = _medication_text(Translator("en"), meds).replace(NBSP, "_")
    assert text == (
        "**08:00**_Ramipril_5_mg, Metoprolol_50_mg_(1/2) · **20:00**_Ramipril_5_mg"
        " · Ibuprofen_(when_needed)"
    )


def test_literal_escapes_markdown():
    assert _literal("A **b** --c-- __d__ ~~e~~ 1-0-1") == (
        "A \\**b\\** \\--c\\-- \\__d\\__ \\~~e\\~~ 1-0-1"
    )


@pytest.mark.parametrize("template", [FULL, BRIEF])
@pytest.mark.parametrize("language", ["en", "sk"])
def test_medications_on_page_1(sample_csv, template, language):
    """The medicines on the patient card; page 1 gets tighter so that it still fits."""
    tr = Translator(language)
    pages = {}
    for medications in ((), MEDICATIONS):
        ctx = _analysis_context(sample_csv, 14, template)
        ctx.patient = Patient(name="John Doe", medications=medications)
        first = _pages(ctx)[0]
        plan = _fit(ctx, tr, 0, first, _note_modules(template, _pages(ctx))[0], {})
        assert plan.tight == bool(medications)
        pdf = ReportPDF(tr, "", "")
        _render(pdf, ctx, tr)
        pages[medications] = pdf.page_no()
    assert pages[()] == pages[MEDICATIONS]


def test_tight_spacing_only_when_it_helps(sample_csv):
    """A page group far over one page keeps the usual spacing."""
    tr = Translator("en")
    ctx = _analysis_context(sample_csv, 14, Template("t", ("details",)))
    plan = _fit(ctx, tr, 0, ("details",), "details", {})
    assert not plan.tight
