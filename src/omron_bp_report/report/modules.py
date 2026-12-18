"""The modules a report is made of; a template (``report.templates``) lists them in order.

Each module renders one part of the report at the current position, from its heading to
its last line. The renderer (``report.pdf``) puts the space between modules, starts the
pages, and may make the chart of a module lower so that its page group fits on a page.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time

from fpdf import FPDF, FontFace
from fpdf.enums import CellBordersLayout
from fpdf.table import Cell, Row, Table

from omron_bp_report import charts
from omron_bp_report.analysis import (
    DAILY_SD_MIN_DAYS,
    DOSE_BAND_HOURS,
    ELEVATED_PULSE,
    HIGH_PULSE_PRESSURE,
    PRE_DOSE_HOURS,
    DoseBand,
    GroupStats,
    LowGroup,
    Period,
    Stat,
    Summary,
    TreatmentPart,
    Window,
    arrhythmia,
    compare_events,
    dose_bands,
    dose_position,
    is_low,
    pulse_bands,
    round_half_up,
    treatment_parts,
    variability,
)
from omron_bp_report.classification import Category
from omron_bp_report.i18n import Translator
from omron_bp_report.models import Event, MeasurementKind, Medication, Reading
from omron_bp_report.report.context import ReportContext
from omron_bp_report.report.document import (
    AFIB_INK,
    BOLD,
    DAY_RULE,
    DAY_RULE_MM,
    EVENT_FILL,
    EVENT_INK,
    FONT,
    INK,
    INK_SECONDARY,
    PANEL,
    ReportPDF,
    heading_row,
    mark,
    mark_widths,
    png_size,
    rgb,
    stripe,
)
from omron_bp_report.report.templates import Template

NBSP = "\u00a0"  # a space where a line does not break


@dataclass(frozen=True, slots=True)
class ChartSize:
    """Heights (inches) of a chart that may get lower so that its page group fits."""

    height_in: float  # the usual height
    compact_in: float  # the usual height in a compact template
    comfort_in: float  # the lowest, when that makes the page group fit on one page
    min_in: float  # the lowest in a compact template, once optional modules are left out

    def start(self, compact: bool) -> float:
        return self.compact_in if compact else self.height_in


@dataclass(slots=True)
class Slot:
    """Where a module is placed, and what it needs to know about the rest of the report."""

    template: Template
    page: tuple[str, ...]  # the modules of its page group, in order
    index: int  # its position in ``page``
    chart_in: float | None = None  # the height of its chart (a module with a ChartSize)
    bold_note: bool = False  # explain the bold values under its heading
    tight: bool = False  # less space, so that its page group fits on one page
    cache: dict[tuple[object, ...], bytes] = field(default_factory=dict)  # charts drawn

    def chart(self, key: tuple[object, ...], draw: Callable[[], bytes]) -> bytes:
        """A chart drawn once per report (it is also drawn when a page is measured)."""
        if key not in self.cache:
            self.cache[key] = draw()
        return self.cache[key]

    def run(self, family: Sequence[str]) -> tuple[tuple[str, ...], int]:
        """The modules of ``family`` right before and after this one (itself included),
        and its position among them."""
        start = self.index
        while start > 0 and self.page[start - 1] in family:
            start -= 1
        end = self.index + 1
        while end < len(self.page) and self.page[end] in family:
            end += 1
        return self.page[start:end], self.index - start


@dataclass(frozen=True, slots=True)
class Module:
    render: Callable[[ReportPDF, ReportContext, Translator, Slot], None]
    chart: ChartSize | None = None  # its chart may get lower so that the page group fits
    bold_values: bool = False  # it has values in bold; one of them explains it per page group
    optional_with: str | None = None  # a compact template may leave it out if it has this one
    shown: Callable[[ReportContext], bool] | None = None  # left out when this says False


# ----------------------------------------------------------------------------- bold values


def _systolic_out(ctx: ReportContext, value: float) -> bool:
    """Above normal (from the first raised category of the scheme) or below the low limit."""
    raised, _ = ctx.analysis.scheme.raised_from
    return (raised is not None and value >= raised) or value < ctx.limits.low_systolic


def _diastolic_out(ctx: ReportContext, value: float) -> bool:
    _, raised = ctx.analysis.scheme.raised_from
    return (raised is not None and value >= raised) or value < ctx.limits.low_diastolic


def _pulse_out(ctx: ReportContext, value: float | None) -> bool:
    return value is not None and not ctx.limits.pulse_min <= value <= ctx.limits.pulse_max


def _bold(outside: bool) -> FontFace | None:
    return BOLD if outside else None


def _value_styles(
    ctx: ReportContext, systolic: int, diastolic: int, pulse: int | None
) -> tuple[FontFace | None, FontFace | None, FontFace | None]:
    """Bold for each value outside the usual range: blood pressure above normal (from the
    first raised category of the scheme) or below the low limits, a pulse outside its range."""
    return (
        _bold(_systolic_out(ctx, systolic)),
        _bold(_diastolic_out(ctx, diastolic)),
        _bold(_pulse_out(ctx, pulse)),
    )


def _value_cells(
    row: Row, ctx: ReportContext, systolic: int, diastolic: int, pulse: int | None
) -> None:
    """The systolic, diastolic and pulse cells of a row, each in bold when out of range."""
    sys_style, dia_style, pulse_style = _value_styles(ctx, systolic, diastolic, pulse)
    row.cell(str(systolic), style=sys_style)
    row.cell(str(diastolic), style=dia_style)
    row.cell(str(pulse) if pulse is not None else "—", style=pulse_style)


def _bold_note_text(ctx: ReportContext, tr: Translator) -> str:
    """What the bold values in the tables mean."""
    scheme = ctx.analysis.scheme
    raised = scheme.first_raised
    raised_systolic, raised_diastolic = scheme.raised_from
    limits = ctx.limits
    params = {
        "low_systolic": limits.low_systolic,
        "low_diastolic": limits.low_diastolic,
        "pulse_min": limits.pulse_min,
        "pulse_max": limits.pulse_max,
    }
    if raised is None:
        return tr.t("pdf.note.bold_low", **params)
    return tr.t(
        "pdf.note.bold",
        systolic=raised_systolic or "—",
        diastolic=raised_diastolic or "—",
        category=tr.category(scheme, raised),
        scheme=tr.scheme_name(scheme),
        **params,
    )


def _bold_note(pdf: ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """The bold note under a heading, before the tables it explains."""
    pdf.paragraph(_bold_note_text(ctx, tr))
    pdf.ln(2)


def _heading(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot, text: str) -> None:
    """The heading of a module, with the bold note under it when the module explains it."""
    pdf.heading(text)
    if slot.bold_note:
        _bold_note(pdf, ctx, tr)


# ----------------------------------------------------------------------- formatting helpers


def _mean_range(
    tr: Translator,
    stat: Stat | None,
    out: Callable[[float], bool] | None = None,
    every: bool = False,
) -> str:
    """``mean (min–max)``; the mean (with ``every`` also the min and max) as markdown bold
    when ``out`` says it is out of range."""
    if stat is None:
        return "—"

    def text(value: float, bold: bool) -> str:
        shown = tr.number(value)
        return f"**{shown}**" if bold and out is not None and out(value) else shown

    mean = text(stat.mean_rounded, True)
    return f"{mean} ({text(stat.min, every)}–{text(stat.max, every)})"


def _detections(tr: Translator, reading: Reading, parts: bool = False) -> str:
    """The detections of a reading; with ``parts``, for a TruRead average also in how many
    of its measurements, as in "AFib (2/3)"."""
    items = []
    for flag, key in (
        ("possible_afib", "detection.afib"),
        ("irregular_heartbeat", "detection.irregular_heartbeat"),
        ("body_movement", "detection.body_movement"),
    ):
        if not getattr(reading, flag):
            continue
        name = tr.t(key)
        if parts and reading.components:
            count = sum(getattr(part, flag) for part in reading.components)
            name = tr.t(
                "pdf.detection_parts", name=name, count=count, total=len(reading.components)
            )
        items.append(name)
    return ", ".join(items)


def _reading_notes(tr: Translator, reading: Reading) -> str:
    items = []
    if reading.kind is MeasurementKind.AVERAGE:
        items.append(tr.t("pdf.truread_average", count=len(reading.components) or 3))
    if reading.symptoms:
        items.append(f"{tr.t('pdf.symptoms')}: {reading.symptoms}")
    if reading.consumed:
        items.append(f"{tr.t('pdf.consumed')}: {reading.consumed}")
    for value in (reading.cuff_wrap, reading.positioning, reading.notes):
        if value:
            items.append(value)
    return "; ".join(items)


def _target_text(target) -> str:
    def span(low: int | None, high: int | None) -> str:
        if low is not None and high is not None:
            return f"{low}–{high}"
        if high is not None:
            return f"≤{high}"
        if low is not None:
            return f"≥{low}"
        return "—"

    return (
        f"{span(target.systolic_min, target.systolic_max)}/"
        f"{span(target.diastolic_min, target.diastolic_max)}"
    )


def _target_note(tr: Translator, ctx: ReportContext) -> str:
    target = ctx.analysis.target
    source = target.source.removesuffix("_modified")
    text = tr.t(
        f"pdf.note.target.{source}",
        range=_target_text(target),
        age=ctx.age if ctx.age is not None else "—",
    )
    if target.source.endswith("_modified"):
        text += " " + tr.t("pdf.note.target.modified")
    return text


# ------------------------------------------------------------------------- summary modules


def _patient(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Patient details and the tiles with the main numbers."""
    analysis, summary = ctx.analysis, ctx.analysis.summary
    patient = ctx.patient
    birth = "—"
    if patient.birth_date:
        birth = tr.date(patient.birth_date)
        if ctx.age is not None:
            birth += f" ({tr.t('pdf.age_years', age=ctx.age)})"
    rows = [
        (tr.t("pdf.patient"), patient.name or "—", tr.t("pdf.created"), tr.datetime(ctx.generated)),
        (
            tr.t("pdf.birth_date"),
            birth,
            tr.t("pdf.readings"),
            tr.t("pdf.readings_on_days", count=summary.count, days=summary.day_count),
        ),
        (tr.t("pdf.sex"), tr.sex(patient.sex), tr.t("pdf.device"), ", ".join(ctx.devices) or "—"),
    ]
    pdf.set_font(FONT, "", 8.5)
    label_style = FontFace(family=FONT, color=INK_SECONDARY, fill_color=PANEL)
    with pdf.table(
        col_widths=(22, 38, 18, 42),
        first_row_as_headings=False,
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "LEFT", "LEFT"),
        line_height=5,
        padding=(1, 2),
        markdown=True,  # the times of the medicines in bold
    ) as table:
        for label1, value1, label2, value2 in rows:
            row = table.row()
            row.cell(label1, style=label_style)
            row.cell(_literal(value1))
            row.cell(label2, style=label_style)
            row.cell(_literal(value2))
        if patient.medications:
            row = table.row()
            row.cell(tr.t("pdf.medication"), style=label_style)
            row.cell(_medication_text(tr, patient.medications), colspan=3)
    pdf.ln(2 if slot.tight else 4)

    # Tiles: 2 rows × 3
    gap = 2 if slot.tight else 3
    tile_w = (pdf.epw - 2 * gap) / 3
    tile_h = 20 if slot.tight else 22
    shift = 1 if slot.tight else 0  # the texts move up in a lower tile
    pulse = summary.pulse
    target = analysis.target
    target_counts = summary.target
    tiles = [
        (
            tr.t("pdf.kpi.mean_bp"),
            f"{summary.mean_systolic}/{summary.mean_diastolic} mmHg",
            None,
            summary.mean_category,
        ),
        (
            tr.t("pdf.kpi.mean_pulse"),
            tr.t("pdf.kpi.pulse_value", value=pulse.mean_rounded) if pulse else "—",
            tr.t("pdf.kpi.range", low=tr.number(pulse.min), high=tr.number(pulse.max))
            if pulse
            else None,
            None,
        ),
        (
            tr.t("pdf.kpi.readings"),
            str(summary.count),
            tr.t("pdf.kpi.readings_sub", days=summary.day_count),
            None,
        ),
        (
            tr.t("pdf.kpi.afib"),
            str(summary.afib),
            tr.t(
                "pdf.kpi.afib_sub",
                percent=tr.percent(analysis.percent(summary.afib)),
                ihb=summary.irregular_heartbeat,
            ),
            None,
        ),
        (
            tr.t(
                "pdf.kpi.above_home",
                systolic=analysis.home_systolic,
                diastolic=analysis.home_diastolic,
            ),
            tr.percent(analysis.percent(summary.above_home)),
            tr.t("pdf.kpi.of_readings", count=summary.above_home, total=summary.count),
            None,
        ),
        (
            tr.t("pdf.kpi.within_target", range=_target_text(target)),
            tr.percent(analysis.percent(target_counts["within"])),
            tr.t(
                "pdf.kpi.target_sub",
                above=tr.percent(analysis.percent(target_counts["above"])),
                below=tr.percent(analysis.percent(target_counts["below"])),
            ),
            None,
        ),
    ]
    pdf.ensure_space(2 * tile_h + gap)
    top = pdf.get_y()
    for index, (label, value, sub, badge) in enumerate(tiles):
        x = pdf.l_margin + (index % 3) * (tile_w + gap)
        y = top + (index // 3) * (tile_h + gap)
        pdf.set_fill_color(*rgb(PANEL))
        pdf.rect(x, y, tile_w, tile_h, style="F", round_corners=True, corner_radius=1.5)
        pdf.set_xy(x + 3, y + 2.5 - shift / 2)
        pdf.set_font(FONT, "", 7.5)
        pdf.set_text_color(*rgb(INK_SECONDARY))
        pdf.cell(tile_w - 6, 4, label)
        pdf.set_xy(x + 3, y + 7.5 - shift)
        pdf.set_font(FONT, "B", 15)
        pdf.set_text_color(*rgb(INK))
        pdf.cell(tile_w - 6, 8, value)
        if badge is not None:
            pdf.badge(x + 3, y + 16 - 2 * shift, tr.category(analysis.scheme, badge), badge)
        elif sub:
            pdf.set_xy(x + 3, y + 16 - 2 * shift)
            pdf.set_font(FONT, "", 7.5)
            pdf.set_text_color(*rgb(INK_SECONDARY))
            pdf.cell(tile_w - 6, 4, sub)
            pdf.set_text_color(*rgb(INK))
    pdf.set_xy(pdf.l_margin, top + 2 * tile_h + gap)


def _medication_text(tr: Translator, medications: Sequence[Medication]) -> str:
    """The medicines by the time they are taken, as markdown with the times in bold:
    "**08:00** Ramipril 5 mg, Metoprolol 50 mg (1/2) · **20:00** Atorvastatin 20 mg";
    the medicines without times come last. A line breaks only between two medicines."""

    def names(group: Iterable[Medication]) -> str:
        return ", ".join(
            _literal(m.name + (f" ({m.dose})" if m.dose else "")).replace(" ", NBSP) for m in group
        )

    times = sorted({t for m in medications for t in m.times})
    parts = [
        f"**{tr.time(t)}**{NBSP}{names(m for m in medications if t in m.times)}" for t in times
    ]
    if other := [m for m in medications if not m.times]:
        parts.append(names(other))
    return " · ".join(parts)


def _literal(text: str) -> str:
    """``text`` in a table with markdown, shown as it is (no bold or other markup)."""
    for marker in ("**", "__", "~~", "--"):
        text = text.replace(marker, "\\" + marker)
    return text


def _statistics(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Mean, SD, min and max of the pressures and the pulse."""
    summary = ctx.analysis.summary
    _heading(pdf, ctx, tr, slot, tr.t("pdf.statistics"))
    pdf.set_font(FONT, "", 8.5)
    # With the rule for bold values (none for pulse pressure and mean arterial pressure).
    stats_rows = [
        (tr.t("pdf.stat.systolic"), summary.systolic, _systolic_out),
        (tr.t("pdf.stat.diastolic"), summary.diastolic, _diastolic_out),
        (tr.t("pdf.stat.pulse"), summary.pulse, _pulse_out),
        (tr.t("pdf.stat.pulse_pressure"), summary.pulse_pressure, None),
        (tr.t("pdf.stat.mean_arterial"), summary.mean_arterial, None),
    ]
    with pdf.table(
        col_widths=(60, 20, 20, 20, 20),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        line_height=5,
        padding=(0.8, 2),
    ) as table:
        table.row(
            [
                "",
                tr.t("pdf.stat.mean"),
                tr.t("pdf.stat.sd"),
                tr.t("pdf.stat.min"),
                tr.t("pdf.stat.max"),
            ]
        )
        for index, (label, stat, out) in enumerate(stats_rows):
            if stat is None:
                table.row([label, "—", "—", "—", "—"], style=stripe(index))
                continue

            def style(value: float, out=out) -> FontFace | None:
                return _bold(out is not None and out(ctx, value))

            mean = round_half_up(stat.mean, 1)  # bold as shown, with one decimal
            row = table.row(style=stripe(index))
            row.cell(label)
            row.cell(tr.number(mean, 1), style=style(mean))
            row.cell(tr.number(stat.sd, 1) if stat.sd else "—")
            row.cell(tr.number(stat.min), style=style(stat.min))
            row.cell(tr.number(stat.max), style=style(stat.max))


def _classification(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """The categories of the scheme with their limits and the number of readings."""
    analysis = ctx.analysis
    scheme = analysis.scheme
    pdf.heading(tr.t("pdf.classification", scheme=tr.scheme_name(scheme)))
    pdf.set_font(FONT, "", 8.5)
    with pdf.table(
        col_widths=(56, 26, 14, 26, 18, 20),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "CENTER", "CENTER", "CENTER", "RIGHT", "RIGHT"),
        line_height=5,
        padding=(0.8, 2),
    ) as table:
        table.row(
            [
                tr.t("pdf.category"),
                tr.t("pdf.systolic_mmhg"),
                "",
                tr.t("pdf.diastolic_mmhg"),
                tr.t("pdf.count"),
                tr.t("pdf.share"),
            ]
        )
        for index, (category, count) in enumerate(analysis.categories):
            text = scheme.range_text(category)
            row = table.row(style=stripe(index))
            # The whole cell in the category colour: this table is also the colour key.
            row.cell(
                tr.category(scheme, category),
                style=FontFace(
                    family=FONT, emphasis="B", color=category.text_color, fill_color=category.color
                ),
            )
            row.cell(text.systolic)
            row.cell(
                tr.t(f"pdf.joiner.{text.joiner}"),
                style=FontFace(family=FONT, color=INK_SECONDARY, size_pt=7),
            )
            row.cell(text.diastolic)
            row.cell(str(count))
            row.cell(tr.percent(analysis.percent(count)))


def _notes(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """What the categories, thresholds, target and bold values mean, and the disclaimer."""
    analysis = ctx.analysis
    space = 0.3 if slot.tight else 1  # between the paragraphs
    reference_key = f"reference.{analysis.scheme.key}"
    pdf.paragraph(
        tr.t("pdf.note.classification", reference=tr.t(reference_key))
        if tr.has(reference_key)
        else tr.t("pdf.note.custom_scheme")
    )
    pdf.ln(space)
    pdf.paragraph(
        tr.t(
            "pdf.note.home_threshold",
            systolic=analysis.home_systolic,
            diastolic=analysis.home_diastolic,
        )
    )
    pdf.ln(space)
    pdf.paragraph(_target_note(tr, ctx))
    pdf.ln(space)
    pdf.paragraph(_bold_note_text(ctx, tr))
    pdf.ln(space)
    pdf.paragraph(tr.t(f"pdf.note.truread_{ctx.truread_mode}"))
    pdf.ln(space)
    pdf.paragraph(tr.t("pdf.disclaimer"), color=INK)


# --------------------------------------------------------------------------- chart modules


def _event_list(pdf: ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """Numbered events (the numbers match the labels in the trend chart)."""
    if not ctx.events:
        return
    pdf.ln(3)
    pdf.subheading(tr.t("pdf.events"))
    pdf.set_font(FONT, "", 8)
    timed = any(event.time for event in ctx.events)  # a time column only when needed
    with pdf.table(
        col_widths=(8, 24, 14, 134) if timed else (8, 24, 148),
        first_row_as_headings=False,
        borders_layout="NONE",
        text_align=("CENTER", "LEFT", "LEFT", "LEFT") if timed else ("CENTER", "LEFT", "LEFT"),
        line_height=4.4,
        padding=(0.7, 2),
    ) as table:
        for number, event in enumerate(ctx.events, start=1):
            row = table.row(style=stripe(number - 1))
            row.cell(str(number), style=FontFace(family=FONT, emphasis="B"))
            row.cell(tr.date(event.day))
            if timed:
                row.cell(tr.time(event.time) if event.time else "")
            row.cell(event.description)


def _trend(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Every reading over time, with the daily means and the events."""
    height_in = slot.chart_in or TREND_CHART.height_in
    png = slot.chart(
        ("trend", height_in), lambda: charts.trend_chart(ctx.analysis, tr, height_in, ctx.events)
    )
    pdf.heading(tr.t("pdf.trend"))
    height = pdf.png(png, pdf.epw)
    pdf.set_y(pdf.get_y() + height + 2)
    pdf.paragraph(tr.t("pdf.trend_note"))
    if ctx.events and slot.template.has("details"):
        # The events are rows of the detailed readings table.
        pdf.ln(1)
        pdf.paragraph(tr.t("pdf.events_in_details"))
    else:
        _event_list(pdf, ctx, tr)


def _categories(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """The number of readings in each category."""
    png = slot.chart(("categories",), lambda: charts.category_chart(ctx.analysis, tr))
    pdf.chart_heading(tr.t("pdf.distribution", scheme=tr.scheme_name(ctx.analysis.scheme)), png)
    height = pdf.png(png, pdf.epw)
    pdf.set_y(pdf.get_y() + height)


def _before_after(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """The means before and after each event, and their change."""
    analysis = ctx.analysis
    comparisons = compare_events(
        analysis.readings, ctx.events, ctx.before_after_days, ctx.period_start, ctx.period_end
    )
    _heading(pdf, ctx, tr, slot, tr.t("pdf.before_after"))
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        col_widths=mark_widths(pdf, (16, 44, 12, 10, 14, 14, 14, 56)),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "LEFT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        heading_row(
            table,
            [
                "",
                tr.t("pdf.period"),
                tr.t("pdf.days_short"),
                tr.t("pdf.n"),
                tr.t("pdf.sys"),
                tr.t("pdf.dia"),
                tr.t("pdf.pulse"),
                tr.t("pdf.category_of_mean"),
            ],
        )
        for comparison in comparisons:
            event_row = _EventRow(comparison.number, comparison.event)
            _event_row(table, tr, event_row, columns=8, date_column=False)
            means = []
            for index, (key, window) in enumerate(
                (("pdf.before", comparison.before), ("pdf.after", comparison.after))
            ):
                means.append(_window_row(table, ctx, tr, tr.t(key), window, index))
            row = table.row(style=stripe(0))
            mark(row)
            row.cell(tr.t("pdf.change"))
            row.cell("", colspan=3)
            before, after = means
            for old, new in zip(before, after, strict=True):
                row.cell(_signed(new - old) if old is not None and new is not None else "—")
            row.cell("")
    pdf.ln(2)
    pdf.paragraph(tr.t("pdf.note.before_after", days=ctx.before_after_days))


def _window_row(
    table: Table, ctx: ReportContext, tr: Translator, label: str, window: Window, index: int
) -> tuple[int | None, int | None, int | None]:
    """A row with the means of a window; returns them (None without readings)."""
    stats = window.stats
    row = table.row(style=stripe(index))
    if stats.systolic is None or stats.diastolic is None:
        mark(row)
        row.cell(label)
        row.cell(_window_dates(tr, window))
        row.cell("0")
        row.cell("0")
        row.cell("—")
        row.cell("—")
        row.cell("—")
        row.cell("")
        return None, None, None
    systolic, diastolic = stats.systolic.mean_rounded, stats.diastolic.mean_rounded
    pulse = stats.pulse.mean_rounded if stats.pulse else None
    category = ctx.analysis.scheme.classify(systolic, diastolic)
    mark(row, category)
    row.cell(label)
    row.cell(_window_dates(tr, window))
    row.cell(str(window.day_count))
    row.cell(str(stats.count))
    _value_cells(row, ctx, systolic, diastolic, pulse)
    row.cell(tr.category(ctx.analysis.scheme, category))
    return systolic, diastolic, pulse


def _window_dates(tr: Translator, window: Window) -> str:
    if window.end <= window.start:
        return "—"
    first, last = window.start.date(), window.last_day
    return tr.date(first) if first == last else f"{tr.date(first)} – {tr.date(last)}"


def _signed(value: int) -> str:
    """A change with its sign: +3, −8 (a minus sign), 0."""
    if value > 0:
        return f"+{value}"
    return f"−{-value}" if value < 0 else "0"


# ---------------------------------------------------------------- time of day and weekday

# Next to each other, these share one heading; the next ones get a subheading.
TIME_MODULES = ("time_of_day", "day_charts", "weekdays")


def _time_heading(
    pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot, own: str | None
) -> None:
    """The heading of a time-of-day or weekday module (``own``: its translation key).

    The first of them gets the heading, the shared one when they are more than one; the
    others get their own subheading, the charts none (they are labelled).
    """
    run, position = slot.run(TIME_MODULES)
    if position == 0:
        key = own if len(run) == 1 and own else "pdf.time_of_day"
        _heading(pdf, ctx, tr, slot, tr.t(key))
        return
    if own:
        pdf.subheading(tr.t(own))
    if slot.bold_note:
        _bold_note(pdf, ctx, tr)


def _group_table(
    pdf: ReportPDF,
    ctx: ReportContext,
    tr: Translator,
    first_column: str,
    rows: Sequence[tuple[list[str], GroupStats]],
) -> None:
    """Mean (min–max) per group; a mean outside the usual range is in bold."""
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        markdown=True,  # **bold** means
        col_widths=(30, 22, 10, 39, 39, 40),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        table.row(
            [
                first_column,
                "",
                tr.t("pdf.n"),
                tr.t("pdf.systolic_mean_range"),
                tr.t("pdf.diastolic_mean_range"),
                tr.t("pdf.pulse_mean_range"),
            ]
        )
        for index, (labels, stats) in enumerate(rows):
            table.row(
                style=stripe(index),
                cells=[
                    *labels,
                    str(stats.count),
                    _mean_range(tr, stats.systolic, lambda v: _systolic_out(ctx, v)),
                    _mean_range(tr, stats.diastolic, lambda v: _diastolic_out(ctx, v)),
                    _mean_range(tr, stats.pulse, lambda v: _pulse_out(ctx, v)),
                ],
            )


def _time_of_day(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Mean (min–max) by time of day: night, morning, afternoon and evening."""
    _time_heading(pdf, ctx, tr, slot, "pdf.by_time_of_day")
    _group_table(
        pdf,
        ctx,
        tr,
        tr.t("pdf.period_column"),
        [([tr.period(p), p.span], stats) for p, stats in ctx.analysis.periods],
    )


def _half_width(pdf: FPDF) -> float:
    """Width of one of two charts side by side, with a 4 mm gap."""
    return (pdf.epw - 4) / 2


def _day_charts(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Two charts side by side: by time of day and by day of the week."""
    _time_heading(pdf, ctx, tr, slot, None)
    analysis = ctx.analysis
    height_in = slot.chart_in or DAY_CHARTS.height_in
    half = _half_width(pdf)
    period_png = slot.chart(
        ("period", height_in), lambda: charts.period_chart(analysis, tr, height_in)
    )
    weekday_png = slot.chart(
        ("weekday", height_in), lambda: charts.weekday_chart(analysis, tr, height_in)
    )
    height = max(half * png_size(png)[1] / png_size(png)[0] for png in (period_png, weekday_png))
    pdf.ensure_space(height + 8)
    pdf.set_font(FONT, "B", 9)
    top = pdf.get_y()
    pdf.cell(half, 5, tr.t("pdf.by_time_of_day"))
    pdf.set_x(pdf.l_margin + half + 4)
    pdf.cell(half, 5, tr.t("pdf.by_weekday"))
    pdf.set_y(top + 6)
    pdf.png(period_png, half)
    pdf.png(weekday_png, half, x=pdf.l_margin + half + 4)
    pdf.set_y(top + 6 + height)


def _weekdays(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Mean (min–max) by day of the week."""
    _time_heading(pdf, ctx, tr, slot, "pdf.by_weekday")
    _group_table(
        pdf,
        ctx,
        tr,
        tr.t("pdf.weekday_column"),
        [([tr.weekday(i), ""], stats) for i, stats in enumerate(ctx.analysis.weekdays)],
    )


# ------------------------------------------------------------------------- reading tables


def _daily(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """The mean of each day with its category and AFib detections."""
    analysis = ctx.analysis
    _heading(pdf, ctx, tr, slot, tr.t("pdf.daily_averages"))
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        col_widths=mark_widths(pdf, (26, 12, 10, 16, 16, 16, 62, 22)),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "LEFT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        heading_row(
            table,
            [
                tr.t("pdf.date"),
                tr.t("pdf.day"),
                tr.t("pdf.n"),
                tr.t("pdf.sys"),
                tr.t("pdf.dia"),
                tr.t("pdf.pulse"),
                tr.t("pdf.category_of_mean"),
                tr.t("detection.afib"),
            ],
        )
        for index, (day, stats) in enumerate(analysis.days):
            assert stats.systolic and stats.diastolic
            category = analysis.scheme.classify(
                stats.systolic.mean_rounded, stats.diastolic.mean_rounded
            )
            row = table.row(style=stripe(index))
            mark(row, category)
            row.cell(tr.date(day))
            row.cell(tr.weekday_short(day.weekday()))
            row.cell(str(stats.count))
            pulse = stats.pulse.mean_rounded if stats.pulse else None
            _value_cells(row, ctx, stats.systolic.mean_rounded, stats.diastolic.mean_rounded, pulse)
            row.cell(tr.category(analysis.scheme, category))
            row.cell(
                str(stats.afib) if stats.afib else "",
                style=FontFace(family=FONT, emphasis="B", color=AFIB_INK),
            )


@dataclass(frozen=True, slots=True)
class _EventRow:
    number: int  # the label of the event in the trend chart
    event: Event


def _with_events(
    readings: Iterable[tuple[Reading, Category]], events: Sequence[Event]
) -> list[tuple[Reading, Category] | _EventRow]:
    """Readings in order, each event placed before the first reading at or after it.

    An event with a time goes between the readings around that time, one without a time
    before the first reading of its day, the same as in the trend chart. Events after the
    last reading come last.
    """
    pending = [_EventRow(number, event) for number, event in enumerate(events, start=1)]
    items: list[tuple[Reading, Category] | _EventRow] = []
    for reading, category in readings:
        while pending and pending[0].event.moment <= reading.timestamp:
            items.append(pending.pop(0))
        items.append((reading, category))
    items.extend(pending)
    return items


def _sub_row_indent(pdf: FPDF, date_text: str, arrow: str) -> float:
    """Left padding of a TruRead row (7 pt) that puts its time under the time of the
    average (7.5 pt), which follows the date."""
    pdf.set_font(FONT, "", 7)
    arrow_width = pdf.get_string_width(arrow)
    pdf.set_font(FONT, "", 7.5)  # also the table font again
    return max(1.5, 1.5 + pdf.get_string_width(date_text) - arrow_width)


def _line_on_new_day(row: Row, day: date, previous_day: date | None) -> date:
    """Draw a thin line above ``row`` when it starts a new day (not above the first day).

    Returns ``day``, the previous day for the next row.
    """
    if previous_day is not None and day != previous_day:
        row.cells = [
            replace(cell, border=CellBordersLayout.TOP) if isinstance(cell, Cell) else cell
            for cell in row.cells
        ]
    return day


def _readings_table(
    pdf: ReportPDF,
    ctx: ReportContext,
    tr: Translator,
    items: Sequence[tuple[Reading, Category] | _EventRow],
    detection_parts: bool = False,
    medication_times: Sequence[time] = (),
) -> None:
    """Readings (and event rows) in time order, with a thin line between days.

    ``detection_parts``: for a TruRead average, how many of its measurements had each
    detection. ``medication_times``: a column with the time after the medicine.
    """
    analysis = ctx.analysis
    after = bool(medication_times)
    bands = dose_bands(medication_times) if after else []
    pdf.set_font(FONT, "", 7.5)
    # The lines between days: the table draws cell borders with the current line style.
    pdf.set_draw_color(*rgb(DAY_RULE))
    pdf.set_line_width(DAY_RULE_MM)
    widths = (29, 21, 9, 9, 12, 47, 20, 33) if after else (31, 10, 10, 13, 52, 24, 40)
    with pdf.table(
        col_widths=mark_widths(pdf, widths),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=(
            "LEFT",
            "LEFT",
            *(("RIGHT",) if after else ()),
            "RIGHT",
            "RIGHT",
            "RIGHT",
            "LEFT",
            "LEFT",
            "LEFT",
        ),
        line_height=4.4,
        padding=(0.7, 1.5),
    ) as table:
        heading_row(
            table,
            [
                tr.t("pdf.date_time"),
                *((tr.t("pdf.after_dose"),) if after else ()),
                tr.t("pdf.sys"),
                tr.t("pdf.dia"),
                tr.t("pdf.pulse"),
                tr.t("pdf.category"),
                tr.t("pdf.detections"),
                tr.t("pdf.notes"),
            ],
        )
        index = -1  # reading rows alternate light and dark grey; event rows are blue
        previous_day: date | None = None
        for item in items:
            if isinstance(item, _EventRow):
                row = _event_row(table, tr, item, columns=len(widths))
                previous_day = _line_on_new_day(row, item.event.day, previous_day)
                continue
            reading, category = item
            index += 1
            row = table.row(style=stripe(index))
            mark(row, category)
            row.cell(tr.datetime(reading.timestamp))
            if after:
                # Less padding on the left: "18:00 +11:59" just fits (aligned right).
                row.cell(_after_text(bands, reading.timestamp), padding=(0.7, 1.5, 0.7, 0.3))
            _value_cells(row, ctx, reading.systolic, reading.diastolic, reading.pulse)
            row.cell(tr.category(analysis.scheme, category))
            row.cell(
                _detections(tr, reading, detection_parts),
                style=FontFace(family=FONT, color=AFIB_INK),
            )
            row.cell(_reading_notes(tr, reading))
            previous_day = _line_on_new_day(row, reading.day, previous_day)
            if ctx.show_truread_individual and reading.kind is MeasurementKind.AVERAGE:
                # Indented so that the times line up with the time of the average above.
                indent = _sub_row_indent(pdf, tr.date(reading.timestamp) + " ", "↳ ")
                for part in reading.components:
                    sub = table.row(style=stripe(index, color=INK_SECONDARY, size_pt=7))
                    mark(sub)
                    sub.cell(f"↳ {tr.time(part.timestamp)}", padding=(0.7, 1.5, 0.7, indent))
                    if after:
                        sub.cell("")
                    _value_cells(sub, ctx, part.systolic, part.diastolic, part.pulse)
                    sub.cell("")
                    sub.cell(_detections(tr, part))
                    sub.cell(tr.t("pdf.truread_single"))
    pdf.reset_lines()


def _event_row(
    table: Table, tr: Translator, item: _EventRow, columns: int, date_column: bool = True
) -> Row:
    """A blue row with an event over ``columns`` columns after the mark: its date (and
    time) in the first of them, or else before its number and description."""
    event = item.event
    when = tr.datetime(event.moment) if event.time else tr.date(event.day)
    text = tr.t("pdf.event_row", number=item.number, description=event.description)
    bold = FontFace(family=FONT, emphasis="B")
    row = table.row(style=FontFace(family=FONT, color=EVENT_INK, fill_color=EVENT_FILL))
    mark(row)
    if date_column:
        # Date and time in the regular weight like the readings (bold "14:30" does not fit).
        row.cell(when)
        row.cell(text, colspan=columns - 1, align="LEFT", style=bold)
    else:
        row.cell(f"{when} · {text}", colspan=columns, align="LEFT", style=bold)
    return row


def _details(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Every reading, with the events as highlighted rows."""
    analysis = ctx.analysis
    _heading(pdf, ctx, tr, slot, tr.t("pdf.details"))
    readings = zip(analysis.readings, analysis.reading_categories, strict=True)
    _readings_table(pdf, ctx, tr, _with_events(readings, ctx.events))


def _arrhythmia(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Readings with a possible AFib or an irregular heartbeat, and their pulse."""
    analysis = ctx.analysis
    result = arrhythmia(analysis.readings)
    _heading(pdf, ctx, tr, slot, tr.t("pdf.arrhythmia"))
    pdf.set_font(FONT, "", 8)
    groups = [
        (tr.t("pdf.possible_afib"), result.afib, result.afib_days),
        (
            tr.t("detection.irregular_heartbeat"),
            result.irregular_heartbeat,
            result.irregular_heartbeat_days,
        ),
        (tr.t("pdf.no_detection"), result.neither, None),
    ]
    with pdf.table(
        markdown=True,  # **bold** means
        col_widths=(42, 20, 16, 20, 30, 52),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        table.row(
            [
                "",
                tr.t("pdf.readings"),
                tr.t("pdf.share"),
                tr.t("pdf.days_short"),
                tr.t("pdf.pressure_mean"),
                tr.t("pdf.pulse_mean_range"),
            ]
        )
        for index, (label, stats, days) in enumerate(groups):
            table.row(
                style=stripe(index),
                cells=[
                    label,
                    str(stats.count),
                    tr.percent(analysis.percent(stats.count)),
                    tr.t("pdf.days_of", days=days, total=result.day_count)
                    if days is not None
                    else "",
                    _pressure_mean(ctx, stats),
                    _mean_range(tr, stats.pulse, lambda v: _pulse_out(ctx, v)),
                ],
            )
    pdf.ln(2)
    pdf.paragraph(tr.t("pdf.note.arrhythmia"))
    detected = [
        (reading, category)
        for reading, category in zip(analysis.readings, analysis.reading_categories, strict=True)
        if reading.possible_afib or reading.irregular_heartbeat
    ]
    if detected:
        pdf.ln(3)
        pdf.subheading(tr.t("pdf.readings_with_detection"))
        _readings_table(pdf, ctx, tr, detected, detection_parts=True)


def _pressure_mean(ctx: ReportContext, stats: GroupStats) -> str:
    """``sys/dia`` of the means, each as markdown bold when out of range; "—" without."""
    if stats.systolic is None or stats.diastolic is None:
        return "—"
    systolic, diastolic = stats.systolic.mean_rounded, stats.diastolic.mean_rounded
    sys_text = f"**{systolic}**" if _systolic_out(ctx, systolic) else str(systolic)
    dia_text = f"**{diastolic}**" if _diastolic_out(ctx, diastolic) else str(diastolic)
    return f"{sys_text}/{dia_text}"


def _pulse(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """How many readings have a slow, normal, raised or fast pulse, and which are outside
    the usual range."""
    analysis, limits = ctx.analysis, ctx.limits
    bands = pulse_bands(analysis.readings, limits.pulse_min, limits.pulse_max)
    total = sum(band.stats.count for band in bands)
    _heading(pdf, ctx, tr, slot, tr.t("pdf.pulse"))
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        markdown=True,  # **bold** means
        col_widths=(46, 24, 24, 26, 60),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        table.row(
            [
                tr.t("pdf.pulse_band"),
                tr.t("pdf.readings"),
                tr.t("pdf.share"),
                tr.t("pdf.days_short"),
                tr.t("pdf.pressure_mean"),
            ]
        )
        for index, band in enumerate(bands):
            table.row(
                style=stripe(index),
                cells=[
                    _band_label(tr, band.low, band.high),
                    str(band.stats.count),
                    tr.percent(100 * band.stats.count / total if total else 0),
                    tr.t("pdf.days_of", days=band.day_count, total=analysis.summary.day_count),
                    _pressure_mean(ctx, band.stats),
                ],
            )
    pulse = analysis.summary.pulse
    pdf.ln(2)
    pdf.paragraph(
        tr.t(
            "pdf.note.pulse",
            mean=pulse.mean_rounded if pulse else "—",
            sd=tr.number(pulse.sd, 1) if pulse and pulse.sd else "—",
            elevated=ELEVATED_PULSE,
        )
    )
    outside = [
        (reading, category)
        for reading, category in zip(analysis.readings, analysis.reading_categories, strict=True)
        if _pulse_out(ctx, reading.pulse)
    ]
    if outside:
        pdf.ln(3)
        pdf.subheading(
            tr.t("pdf.readings_pulse_outside", low=limits.pulse_min, high=limits.pulse_max)
        )
        _readings_table(pdf, ctx, tr, outside, detection_parts=True)


def _band_label(tr: Translator, low: int | None, high: int | None) -> str:
    if low is None:
        return tr.t("pdf.band_below", value=high + 1 if high is not None else "—")
    if high is None:
        return tr.t("pdf.band_above", value=low - 1)
    return f"{low}–{high}"


def _variability(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """How much the blood pressure varies: overall, from day to day and between morning
    and evening, and the pulse pressure."""
    analysis, summary = ctx.analysis, ctx.analysis.summary
    result = variability(analysis)
    _heading(pdf, ctx, tr, slot, tr.t("pdf.variability"))
    pdf.set_font(FONT, "", 8.5)

    def mean_cells(row: Row, stats: GroupStats | Summary) -> tuple[float, float] | None:
        """The systolic and diastolic means with one decimal, in bold when out of range."""
        if stats.systolic is None or stats.diastolic is None:
            row.cell("—")
            row.cell("—")
            return None
        systolic = round_half_up(stats.systolic.mean, 1)
        diastolic = round_half_up(stats.diastolic.mean, 1)
        row.cell(tr.number(systolic, 1), style=_bold(_systolic_out(ctx, systolic)))
        row.cell(tr.number(diastolic, 1), style=_bold(_diastolic_out(ctx, diastolic)))
        return systolic, diastolic

    with pdf.table(
        col_widths=(90, 45, 45),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "RIGHT", "RIGHT"),
        line_height=5,
        padding=(0.8, 2),
    ) as table:
        table.row(["", tr.t("pdf.systolic_mmhg"), tr.t("pdf.diastolic_mmhg")])
        rows = iter(range(100))  # the stripe index of each row

        row = table.row(style=stripe(next(rows)))
        row.cell(tr.t("pdf.stat.mean"))
        mean_cells(row, summary)
        for key, values in (
            ("pdf.var.sd", (summary.systolic.sd, summary.diastolic.sd)),
            ("pdf.var.cv", (result.systolic_cv, result.diastolic_cv)),
            ("pdf.var.sd_daily", (result.daily_systolic_sd, result.daily_diastolic_sd)),
        ):
            row = table.row(style=stripe(next(rows)))
            row.cell(tr.t(key))
            for value in values:
                if value is None:
                    row.cell("—")
                elif key == "pdf.var.cv":
                    row.cell(tr.percent(value, 1))
                else:
                    row.cell(tr.number(value, 1))

        means = []
        for part in (result.morning, result.evening):
            if part is None:
                continue
            period, stats = part
            row = table.row(style=stripe(next(rows)))
            row.cell(tr.t("pdf.var.period_mean", period=tr.period(period), span=period.span))
            means.append((period, mean_cells(row, stats)))
        if len(means) == 2 and all(values for _, values in means):
            (morning, (m_sys, m_dia)), (evening, (e_sys, e_dia)) = means
            row = table.row(style=stripe(next(rows)))
            row.cell(
                tr.t("pdf.var.difference", first=tr.period(morning), second=tr.period(evening))
            )
            row.cell(_signed_number(tr, m_sys - e_sys))
            row.cell(_signed_number(tr, m_dia - e_dia))

        row = table.row(style=stripe(next(rows)))
        row.cell(tr.t("pdf.var.pulse_pressure"))
        row.cell(_mean_range(tr, summary.pulse_pressure), colspan=2)
        row = table.row(style=stripe(next(rows)))
        row.cell(tr.t("pdf.var.high_pulse_pressure", value=HIGH_PULSE_PRESSURE))
        share = tr.percent(analysis.percent(result.high_pulse_pressure))
        row.cell(f"{result.high_pulse_pressure} ({share})", colspan=2)
    pdf.ln(2)
    pdf.paragraph(
        tr.t("pdf.note.variability", days=DAILY_SD_MIN_DAYS, pulse_pressure=HIGH_PULSE_PRESSURE)
    )


def _signed_number(tr: Translator, value: float) -> str:
    """A change with one decimal and its sign: +3,5, −0,8 (a minus sign), 0,0."""
    text = tr.number(abs(value), 1)
    rounded = round_half_up(value, 1)
    if rounded > 0:
        return f"+{text}"
    return f"−{text}" if rounded < 0 else text


def _low_pressure(pdf: ReportPDF, ctx: ReportContext, tr: Translator, slot: Slot) -> None:
    """Readings below the low limits by the time after the medicine (or by time of day),
    divided by the events, and a list of them."""
    analysis, limits = ctx.analysis, ctx.limits
    times = ctx.patient.medication_times
    periods = [period for period, _ in analysis.periods]
    parts = treatment_parts(analysis.readings, ctx.events, limits, times, periods)
    _heading(pdf, ctx, tr, slot, tr.t("pdf.low_pressure"))
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        markdown=True,  # **bold** values
        col_widths=mark_widths(pdf, (50, 22, 10, 34, 34, 30)),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        heading_row(
            table,
            [
                tr.t("pdf.after_medicine" if times else "pdf.period_column"),
                "",
                tr.t("pdf.n"),
                tr.t("pdf.systolic_mean_range"),
                tr.t("pdf.diastolic_mean_range"),
                tr.t("pdf.low_count"),
            ],
        )
        divided = len(parts) > 1 or bool(parts and parts[0].events)
        for part in parts:
            if divided:
                _part_rows(table, ctx, tr, part)
            for index, group in enumerate(part.groups):
                label, span = _group_label(tr, group.key, times, periods)
                _low_row(table, ctx, tr, index, label, span, group)
    notes = [
        tr.t(
            "pdf.note.low_pressure",
            systolic=limits.low_systolic,
            diastolic=limits.low_diastolic,
        )
    ]
    if times:
        notes.append(
            tr.t(
                "pdf.note.low_pressure_medicine"
                if len(times) == 1
                else "pdf.note.low_pressure_doses",
                times=", ".join(tr.time(t) for t in times),
                hours=PRE_DOSE_HOURS,
            )
        )
    if ctx.events:
        notes.append(tr.t("pdf.note.low_pressure_events"))
    pdf.ln(2)
    pdf.paragraph(" ".join(notes))
    low = [
        (reading, category)
        for reading, category in zip(analysis.readings, analysis.reading_categories, strict=True)
        if is_low(reading, limits)
    ]
    if low:
        pdf.ln(3)
        pdf.subheading(tr.t("pdf.low_readings"))
        items = _with_events(low, ctx.events)
        _readings_table(pdf, ctx, tr, items, detection_parts=True, medication_times=times)


def _part_rows(table: Table, ctx: ReportContext, tr: Translator, part: TreatmentPart) -> None:
    """The rows that start a part: its events, or for the part before them its dates."""
    if part.events:
        for index in part.events:
            item = _EventRow(index + 1, ctx.events[index])
            _event_row(table, tr, item, columns=6, date_column=False)
        return
    first, last = part.readings[0].day, part.readings[-1].day
    dates = tr.date(first) if first == last else f"{tr.date(first)} – {tr.date(last)}"
    row = table.row(style=FontFace(family=FONT, emphasis="B", fill_color=PANEL))
    mark(row)
    row.cell(f"{dates} · {tr.t('pdf.before_event', number=1)}", colspan=6, align="LEFT")


def _group_label(
    tr: Translator, key: int, times: Sequence[time], periods: Sequence[Period]
) -> tuple[str, str]:
    """The name and the clock times of a dose band (or of a time-of-day period)."""
    if not times:
        return tr.period(periods[key]), periods[key].span
    bands = dose_bands(times)
    band = bands[key]
    low, high = _hours(tr, band.start), _hours(tr, band.end)
    if len({b.at for b in bands}) == 1:  # one dose a day
        if band.band == 0:
            label = tr.t("pdf.before_medicine", hours=PRE_DOSE_HOURS)
        elif band.band <= len(DOSE_BAND_HOURS):
            label = tr.t("pdf.hours_after", low=low, high=high)
        else:
            label = tr.t("pdf.hours_after_open", low=low)
    else:
        dose = Period.format_minutes(band.at)
        if band.band == 0:
            label = tr.t("pdf.before_dose_at", time=dose)
        else:
            label = tr.t("pdf.hours_after_dose", low=low, high=high, time=dose)
    start, end = (band.at + band.start) % 1440, (band.at + band.end) % 1440
    return label, f"{Period.format_minutes(start)}–{Period.format_minutes(end)}"


def _hours(tr: Translator, minutes: int) -> str:
    return tr.number(abs(minutes) / 60, 0 if minutes % 60 == 0 else 1)


def _low_row(
    table: Table,
    ctx: ReportContext,
    tr: Translator,
    index: int,
    label: str,
    span: str,
    group: LowGroup,
) -> None:
    stats = group.stats
    row = table.row(style=stripe(index))
    if stats.systolic and stats.diastolic:
        systolic, diastolic = stats.systolic.mean_rounded, stats.diastolic.mean_rounded
        mark(row, ctx.analysis.scheme.classify(systolic, diastolic))
    else:
        mark(row)
    row.cell(label)
    row.cell(span)
    row.cell(str(stats.count))
    row.cell(_mean_range(tr, stats.systolic, lambda v: _systolic_out(ctx, v), every=True))
    row.cell(_mean_range(tr, stats.diastolic, lambda v: _diastolic_out(ctx, v), every=True))
    share = tr.percent(100 * group.low / stats.count) if stats.count else ""
    row.cell(f"{group.low} ({share})" if group.low else "0")


def _offset_text(minutes: int) -> str:
    """The time after a dose, or before it (negative): +0:23, −0:38."""
    hours, rest = divmod(abs(minutes), 60)
    return f"{'−' if minutes < 0 else '+'}{hours}:{rest:02d}"


def _after_text(bands: Sequence[DoseBand], moment: datetime) -> str:
    """The time from the dose of the band of ``moment``; with several doses a day, also the
    time of that dose: "09:00 +0:23"."""
    index, minutes = dose_position(moment, bands)
    if len({band.at for band in bands}) == 1:
        return _offset_text(minutes)
    return f"{Period.format_minutes(bands[index].at)} {_offset_text(minutes)}"


# ------------------------------------------------------------------------------ registry

# The trend chart is lower in a compact template, and may get lower still to fit a page.
TREND_CHART = ChartSize(height_in=4.4, compact_in=3.8, comfort_in=3.2, min_in=2.6)
# The time-of-day and weekday charts; lower, they keep a short daily table on their page.
DAY_CHARTS = ChartSize(height_in=2.5, compact_in=2.5, comfort_in=1.6, min_in=1.6)

NOTES = "notes"  # this module also explains the bold values

MODULES: dict[str, Module] = {
    "patient": Module(_patient),
    "statistics": Module(_statistics, bold_values=True),
    "variability": Module(_variability, bold_values=True),
    "classification": Module(_classification),
    NOTES: Module(_notes),
    "trend": Module(_trend, chart=TREND_CHART),
    # Left out of a compact page that is too full: the classification has the same numbers.
    "categories": Module(_categories, optional_with="classification"),
    # Only with events in the report period.
    "before_after": Module(_before_after, bold_values=True, shown=lambda ctx: bool(ctx.events)),
    "low_pressure": Module(_low_pressure, bold_values=True),
    "time_of_day": Module(_time_of_day, bold_values=True),
    "day_charts": Module(_day_charts, chart=DAY_CHARTS),
    "weekdays": Module(_weekdays, bold_values=True),
    "daily": Module(_daily, bold_values=True),
    # Only when the monitor measured the pulse.
    "pulse": Module(
        _pulse, bold_values=True, shown=lambda ctx: ctx.analysis.summary.pulse is not None
    ),
    "arrhythmia": Module(_arrhythmia, bold_values=True),
    "details": Module(_details, bold_values=True),
}
