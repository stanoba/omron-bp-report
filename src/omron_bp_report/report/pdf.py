"""PDF report renderer (fpdf2, A4 portrait).

Full layout: summary, charts, analysis (time of day, weekday, daily averages) and
detailed readings; each section can be switched off in the config. Brief layout:
exactly two pages, the summary and an overview (trend, time of day, categories).
Text uses DejaVu Sans, which ships with matplotlib and covers Slovak diacritics.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

import matplotlib
from fpdf import FPDF, FontFace
from fpdf.enums import CellBordersLayout, XPos, YPos
from fpdf.table import Cell, Row, Table

from omron_bp_report import __url__, __version__, charts
from omron_bp_report.analysis import Analysis, GroupStats, Stat, round_half_up
from omron_bp_report.classification import Category
from omron_bp_report.i18n import Translator
from omron_bp_report.models import Event, Limits, MeasurementKind, Patient, Reading

FONT = "DejaVu"
FONT_DIR = Path(matplotlib.get_data_path()) / "fonts" / "ttf"

INK = "#191919"
INK_SECONDARY = "#666666"
RULE = "#C2C2C2"
ACCENT = "#257DE0"
PANEL = "#F3F5F7"
HEADING_FILL = "#595959"  # table heading row, white bold text
HEADING_INK = "#FFFFFF"
ROW_LIGHT = "#F2F2F2"  # table rows alternate light and dark grey
ROW_DARK = "#D9D9D9"
AFIB = "#DC3C3D"
AFIB_INK = "#B42318"  # darker red for AFib text, readable on both row greys
EVENT_FILL = "#D3E5FA"  # event rows in the detailed readings: light blue, bold dark blue text
EVENT_INK = "#0B3F7F"
ANALYSIS_CHART_HEIGHT_IN = 2.5  # the time-of-day and weekday charts on the analysis page
ANALYSIS_CHART_MIN_IN = 1.6  # lowest, to keep the daily averages on the same page
DAY_RULE = "#595959"  # the thin line between days in the detailed readings
DAY_RULE_MM = 0.25
MARK_MM = 2.2  # the line in the category colour at the start of a table row

# Brief overview: a lower trend chart, so the page also fits the time-of-day table and the
# category chart. Events take room: the chart first gets a bit lower (down to
# BRIEF_TREND_COMFORT_IN); if that is not enough, the category chart is left out (the
# summary page has the same numbers) and the chart may get as low as BRIEF_TREND_MIN_IN.
BRIEF_TREND_HEIGHT_IN = 3.8
BRIEF_TREND_COMFORT_IN = 3.2
BRIEF_TREND_MIN_IN = 2.6
HEADING_MM = 10.5  # height of pdf.heading() including the space after it
A4_HEIGHT_MM = 297
MM_PER_IN = 25.4


@dataclass(slots=True)
class ReportContext:
    """Everything the renderer needs besides the translator."""

    analysis: Analysis
    patient: Patient
    age: int | None
    devices: Sequence[str]
    period_start: date
    period_end: date
    truread_mode: str = "average"
    show_truread_individual: bool = False
    sections: dict[str, bool] = field(
        default_factory=lambda: dict.fromkeys(("summary", "charts", "analysis", "details"), True)
    )
    layout: str = "full"
    events: Sequence[Event] = ()  # events within the report period, sorted by date
    limits: Limits = field(default_factory=Limits)  # with the scheme: which values are bold
    generated: datetime = field(default_factory=datetime.now)


def _rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _png_size(data: bytes) -> tuple[int, int]:
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class _ReportPDF(FPDF):
    def __init__(
        self,
        tr: Translator,
        header_text: str,
        footer_text: str,
        page_format: str | tuple[float, float] = "A4",
    ) -> None:
        super().__init__(orientation="P", unit="mm", format=page_format)
        self.tr = tr
        self.header_text = header_text
        self.footer_text = footer_text
        self.set_margins(15, 17, 15)
        self.set_auto_page_break(True, margin=17)
        self.add_font(FONT, "", FONT_DIR / "DejaVuSans.ttf")
        self.add_font(FONT, "B", FONT_DIR / "DejaVuSans-Bold.ttf")
        self.add_font(FONT, "I", FONT_DIR / "DejaVuSans-Oblique.ttf")
        self.set_font(FONT, size=9)
        self.reset_lines()

    def reset_lines(self) -> None:
        self.set_draw_color(*_rgb(RULE))
        self.set_line_width(0.2)

    # ----------------------------------------------------------------- page furniture

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font(FONT, "", 7.5)
        self.set_text_color(*_rgb(INK_SECONDARY))
        self.set_xy(self.l_margin, 8)
        self.cell(self.epw, 4, self.header_text, align="L")
        # In its own graphics state: a table breaking to a new page keeps its line style.
        with self.local_context(draw_color=_rgb(RULE), line_width=0.2):
            self.line(self.l_margin, 13, self.l_margin + self.epw, 13)
        self.set_xy(self.l_margin, self.t_margin)
        self.set_text_color(*_rgb(INK))

    def footer(self) -> None:
        self.set_y(-11)
        self.set_font(FONT, "", 7)
        self.set_text_color(*_rgb(INK_SECONDARY))
        # The project URL inside the footer text is a clickable link.
        head, url, tail = self.footer_text.partition(__url__)
        self.write(4, head)
        if url:
            self.write(4, url, link=url)
        self.write(4, tail)
        self.set_x(self.l_margin)
        self.cell(0, 4, self.tr.t("pdf.page", page=self.page_no(), total="{nb}"), align="R")
        self.set_text_color(*_rgb(INK))

    # ----------------------------------------------------------------- building blocks

    def ensure_space(self, height: float) -> None:
        if self.get_y() + height > self.page_break_trigger:
            self.add_page()

    def heading(self, text: str, space_after: float = 3) -> None:
        self.ensure_space(30)
        self.set_font(FONT, "B", 12)
        self.set_text_color(*_rgb(INK))
        self.cell(0, 7, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*_rgb(ACCENT))
        self.set_line_width(0.6)
        y = self.get_y() + 0.5
        self.line(self.l_margin, y, self.l_margin + 18, y)
        self.reset_lines()
        self.set_y(y + space_after)

    def subheading(self, text: str) -> None:
        self.ensure_space(20)
        self.set_font(FONT, "B", 9.5)
        self.set_text_color(*_rgb(INK))
        self.cell(0, 6, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def paragraph(self, text: str, size: float = 7.5, color: str = INK_SECONDARY) -> None:
        self.set_font(FONT, "", size)
        self.set_text_color(*_rgb(color))
        self.multi_cell(0, size * 0.5, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(*_rgb(INK))

    def chart_heading(self, text: str, png: bytes) -> None:
        """A heading that always lands on the same page as the chart below it."""
        px_w, px_h = _png_size(png)
        self.ensure_space(HEADING_MM + self.epw * px_h / px_w)
        self.heading(text)

    def png(self, data: bytes, width: float, x: float | None = None) -> float:
        """Place a PNG at the current position; returns its height in mm."""
        px_w, px_h = _png_size(data)
        height = width * px_h / px_w
        self.ensure_space(height)
        self.image(data, x=x if x is not None else self.l_margin, y=self.get_y(), w=width, h=height)
        return height

    def badge(self, x: float, y: float, text: str, category: Category, size: float = 7.5) -> None:
        self.set_font(FONT, "B", size)
        width = self.get_string_width(text) + 4
        self.set_fill_color(*_rgb(category.color))
        self.rect(x, y, width, size * 0.6, style="F", round_corners=True, corner_radius=1)
        self.set_text_color(*_rgb(category.text_color))
        self.set_xy(x, y)
        self.cell(width, size * 0.6, text, align="C")
        self.set_text_color(*_rgb(INK))

    def table_heading_style(self) -> FontFace:
        return FontFace(family=FONT, emphasis="B", color=HEADING_INK, fill_color=HEADING_FILL)


def _stripe(index: int, **style) -> FontFace:
    """Row style: light and dark grey backgrounds alternate (index counted from 0)."""
    return FontFace(fill_color=ROW_LIGHT if index % 2 == 0 else ROW_DARK, **style)


def _mark_widths(pdf: FPDF, widths: Sequence[float]) -> tuple[float, ...]:
    """Column widths with a first column MARK_MM wide for the category mark.

    Without a table width, fpdf2 shares the page width among the columns in proportion
    to their widths; the others keep their proportions and lose MARK_MM between them.
    """
    total = sum(widths)
    return (total * MARK_MM / (pdf.epw - MARK_MM), *widths)


def _mark(row: Row, category: Category | None = None) -> None:
    """The first cell of a row: a thin line in the category colour, or empty."""
    style = FontFace(fill_color=category.color) if category else None
    row.cell("", padding=(0, 0), style=style)


BOLD = FontFace(emphasis="B")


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
        text = tr.t("pdf.note.bold_low", **params)
    else:
        text = tr.t(
            "pdf.note.bold",
            systolic=raised_systolic or "—",
            diastolic=raised_diastolic or "—",
            category=tr.category(scheme, raised),
            scheme=tr.scheme_name(scheme),
            **params,
        )
    return text


def _bold_note(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """The bold note under a heading, before the tables it explains."""
    pdf.paragraph(_bold_note_text(ctx, tr))
    pdf.ln(2)


def _heading_row(table: Table, titles: Sequence[str]) -> None:
    """The heading row of a table with a category mark column."""
    row = table.row()
    _mark(row)
    for title in titles:
        row.cell(title)


# --------------------------------------------------------------------------- formatting helpers


def _mean_range(
    tr: Translator, stat: Stat | None, out: Callable[[float], bool] | None = None
) -> str:
    """``mean (min–max)``; the mean as markdown bold when ``out`` says it is out of range."""
    if stat is None:
        return "—"
    mean = str(stat.mean_rounded)
    if out is not None and out(stat.mean_rounded):
        mean = f"**{mean}**"
    return f"{mean} ({tr.number(stat.min)}–{tr.number(stat.max)})"


def _detections(tr: Translator, reading: Reading) -> str:
    items = []
    if reading.possible_afib:
        items.append(tr.t("detection.afib"))
    if reading.irregular_heartbeat:
        items.append(tr.t("detection.irregular_heartbeat"))
    if reading.body_movement:
        items.append(tr.t("detection.body_movement"))
    return ", ".join(items)


def _notes(tr: Translator, reading: Reading) -> str:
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


# --------------------------------------------------------------------------- sections


def _summary(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    analysis, summary = ctx.analysis, ctx.analysis.summary
    scheme = analysis.scheme

    pdf.set_font(FONT, "B", 20)
    pdf.cell(0, 10, tr.t("report.title"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(FONT, "", 10.5)
    pdf.set_text_color(*_rgb(INK_SECONDARY))
    subtitle = f"{tr.date(ctx.period_start)} – {tr.date(ctx.period_end)}"
    if ctx.layout == "brief":
        subtitle += f" · {tr.t('report.brief')}"
    pdf.cell(0, 6, subtitle, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*_rgb(INK))
    pdf.ln(3)

    # Patient block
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
    ) as table:
        for label1, value1, label2, value2 in rows:
            row = table.row()
            row.cell(label1, style=label_style)
            row.cell(value1)
            row.cell(label2, style=label_style)
            row.cell(value2)
    pdf.ln(4)

    # KPI tiles: 2 rows × 3
    gap = 3
    tile_w = (pdf.epw - 2 * gap) / 3
    tile_h = 22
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
            tr.t("pdf.kpi.within_target", range=_target_text(tr, target)),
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
        pdf.set_fill_color(*_rgb(PANEL))
        pdf.rect(x, y, tile_w, tile_h, style="F", round_corners=True, corner_radius=1.5)
        pdf.set_xy(x + 3, y + 2.5)
        pdf.set_font(FONT, "", 7.5)
        pdf.set_text_color(*_rgb(INK_SECONDARY))
        pdf.cell(tile_w - 6, 4, label)
        pdf.set_xy(x + 3, y + 7.5)
        pdf.set_font(FONT, "B", 15)
        pdf.set_text_color(*_rgb(INK))
        pdf.cell(tile_w - 6, 8, value)
        if badge is not None:
            pdf.badge(x + 3, y + 16, tr.category(scheme, badge), badge)
        elif sub:
            pdf.set_xy(x + 3, y + 16)
            pdf.set_font(FONT, "", 7.5)
            pdf.set_text_color(*_rgb(INK_SECONDARY))
            pdf.cell(tile_w - 6, 4, sub)
            pdf.set_text_color(*_rgb(INK))
    pdf.set_xy(pdf.l_margin, top + 2 * tile_h + gap + 5)

    # Statistics
    pdf.heading(tr.t("pdf.statistics"))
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
                table.row([label, "—", "—", "—", "—"], style=_stripe(index))
                continue

            def style(value: float, out=out) -> FontFace | None:
                return _bold(out is not None and out(ctx, value))

            mean = round_half_up(stat.mean, 1)  # bold as shown, with one decimal
            row = table.row(style=_stripe(index))
            row.cell(label)
            row.cell(tr.number(mean, 1), style=style(mean))
            row.cell(tr.number(stat.sd, 1) if stat.sd else "—")
            row.cell(tr.number(stat.min), style=style(stat.min))
            row.cell(tr.number(stat.max), style=style(stat.max))
    pdf.ln(4)

    # Classification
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
            row = table.row(style=_stripe(index))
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
    pdf.ln(3)

    reference_key = f"reference.{scheme.key}"
    pdf.paragraph(
        tr.t("pdf.note.classification", reference=tr.t(reference_key))
        if tr.has(reference_key)
        else tr.t("pdf.note.custom_scheme")
    )
    pdf.ln(1)
    pdf.paragraph(
        tr.t(
            "pdf.note.home_threshold",
            systolic=analysis.home_systolic,
            diastolic=analysis.home_diastolic,
        )
    )
    pdf.ln(1)
    pdf.paragraph(_target_note(tr, ctx))
    pdf.ln(1)
    pdf.paragraph(_bold_note_text(ctx, tr))
    pdf.ln(1)
    pdf.paragraph(tr.t(f"pdf.note.truread_{ctx.truread_mode}"))
    pdf.ln(1)
    pdf.paragraph(tr.t("pdf.disclaimer"), color=INK)


def _target_text(tr: Translator, target) -> str:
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
        range=_target_text(tr, target),
        age=ctx.age if ctx.age is not None else "—",
    )
    if target.source.endswith("_modified"):
        text += " " + tr.t("pdf.note.target.modified")
    return text


def _event_list(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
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
            row = table.row(style=_stripe(number - 1))
            row.cell(str(number), style=FontFace(family=FONT, emphasis="B"))
            row.cell(tr.date(event.day))
            if timed:
                row.cell(tr.time(event.time) if event.time else "")
            row.cell(event.description)


def _charts(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    pdf.add_page()
    pdf.heading(tr.t("pdf.trend"))
    height = pdf.png(charts.trend_chart(ctx.analysis, tr, events=ctx.events), pdf.epw)
    pdf.set_y(pdf.get_y() + height + 2)
    pdf.paragraph(tr.t("pdf.trend_note"))
    if ctx.events and ctx.sections.get("details", True):
        # The events are rows of the detailed readings table.
        pdf.ln(1)
        pdf.paragraph(tr.t("pdf.events_in_details"))
    else:
        _event_list(pdf, ctx, tr)
    pdf.ln(5)
    category_png = charts.category_chart(ctx.analysis, tr)
    pdf.chart_heading(
        tr.t("pdf.distribution", scheme=tr.scheme_name(ctx.analysis.scheme)), category_png
    )
    height = pdf.png(category_png, pdf.epw)
    pdf.set_y(pdf.get_y() + height + 2)


def _group_table(
    pdf: _ReportPDF,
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
                style=_stripe(index),
                cells=[
                    *labels,
                    str(stats.count),
                    _mean_range(tr, stats.systolic, lambda v: _systolic_out(ctx, v)),
                    _mean_range(tr, stats.diastolic, lambda v: _diastolic_out(ctx, v)),
                    _mean_range(tr, stats.pulse, lambda v: _pulse_out(ctx, v)),
                ],
            )


def _period_table(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    analysis = ctx.analysis
    _group_table(
        pdf,
        ctx,
        tr,
        tr.t("pdf.period_column"),
        [([tr.period(p), p.span], stats) for p, stats in analysis.periods],
    )


def _analysis(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """Time of day, weekdays and daily averages.

    When the daily averages would leave only a few rows on the next page, the two charts
    get lower (down to ANALYSIS_CHART_MIN_IN) so that the whole section fits on one page.
    A longer table is left to continue on the next page.
    """
    chart_in = ANALYSIS_CHART_HEIGHT_IN
    overflow = _analysis_overflow(ctx, tr, chart_in)
    if overflow > 0:
        # The charts are placed at half the content width: their height in mm is in
        # proportion to the figure height (0.5 mm to spare for rounding).
        shrink_in = (overflow + 0.5) * charts.HALF_WIDTH_IN / _half_width(pdf)
        if chart_in - shrink_in >= ANALYSIS_CHART_MIN_IN:
            chart_in -= shrink_in
    pdf.add_page()
    _analysis_content(pdf, ctx, tr, chart_in)


def _half_width(pdf: FPDF) -> float:
    """Width of one of two charts side by side, with a 4 mm gap."""
    return (pdf.epw - 4) / 2


def _analysis_overflow(ctx: ReportContext, tr: Translator, chart_in: float) -> float:
    """How many mm of the analysis section do not fit on one A4 page (0 if it fits).

    The section is laid out on a very tall probe page, so nothing breaks to a new page.
    """
    probe = _ReportPDF(tr, "", "", page_format=(210, 3 * A4_HEIGHT_MM))
    probe.add_page()
    _analysis_content(probe, ctx, tr, chart_in)
    available = A4_HEIGHT_MM - probe.t_margin - probe.b_margin
    return max(0.0, probe.get_y() - probe.t_margin - available)


def _analysis_content(pdf: _ReportPDF, ctx: ReportContext, tr: Translator, chart_in: float) -> None:
    analysis = ctx.analysis
    pdf.heading(tr.t("pdf.time_of_day"))
    _bold_note(pdf, ctx, tr)  # for all tables of this page
    _period_table(pdf, ctx, tr)
    pdf.ln(6)

    half = _half_width(pdf)
    period_png = charts.period_chart(analysis, tr, chart_in)
    weekday_png = charts.weekday_chart(analysis, tr, chart_in)
    height = max(half * _png_size(png)[1] / _png_size(png)[0] for png in (period_png, weekday_png))
    pdf.ensure_space(height + 8)
    pdf.set_font(FONT, "B", 9)
    top = pdf.get_y()
    pdf.cell(half, 5, tr.t("pdf.by_time_of_day"))
    pdf.set_x(pdf.l_margin + half + 4)
    pdf.cell(half, 5, tr.t("pdf.by_weekday"))
    pdf.set_y(top + 6)
    pdf.png(period_png, half)
    pdf.png(weekday_png, half, x=pdf.l_margin + half + 4)
    pdf.set_y(top + 6 + height + 4)

    pdf.subheading(tr.t("pdf.by_weekday"))
    _group_table(
        pdf,
        ctx,
        tr,
        tr.t("pdf.weekday_column"),
        [([tr.weekday(i), ""], stats) for i, stats in enumerate(analysis.weekdays)],
    )
    pdf.ln(6)

    pdf.heading(tr.t("pdf.daily_averages"))
    pdf.set_font(FONT, "", 8)
    with pdf.table(
        col_widths=_mark_widths(pdf, (26, 12, 10, 16, 16, 16, 62, 22)),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "LEFT", "RIGHT"),
        line_height=4.8,
        padding=(0.8, 2),
    ) as table:
        _heading_row(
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
            row = table.row(style=_stripe(index))
            _mark(row, category)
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


def _overview(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """Second page of the brief layout: trend, events, time of day and categories."""
    category_png: bytes | None = charts.category_chart(ctx.analysis, tr)
    overflow = _overview_overflow(ctx, tr, category_png)
    if overflow > (BRIEF_TREND_HEIGHT_IN - BRIEF_TREND_COMFORT_IN) * MM_PER_IN:
        category_png = None
        overflow = _overview_overflow(ctx, tr, None)
    trend_mm = max(BRIEF_TREND_HEIGHT_IN * MM_PER_IN - overflow, BRIEF_TREND_MIN_IN * MM_PER_IN)
    trend_png = charts.trend_chart(ctx.analysis, tr, trend_mm / MM_PER_IN, ctx.events)
    pdf.add_page()
    _overview_content(pdf, ctx, tr, category_png, trend_png=trend_png)


def _overview_content(
    pdf: _ReportPDF,
    ctx: ReportContext,
    tr: Translator,
    category_png: bytes | None,
    trend_png: bytes | None = None,
    trend_height_mm: float = 0,
) -> None:
    """Lay out the overview; without ``trend_png`` only its space is left free."""
    analysis = ctx.analysis
    pdf.heading(tr.t("pdf.trend"))
    if trend_png is not None:
        trend_height_mm = pdf.png(trend_png, pdf.epw)
    pdf.set_y(pdf.get_y() + trend_height_mm + 2)
    pdf.paragraph(tr.t("pdf.trend_note"))
    _event_list(pdf, ctx, tr)
    pdf.ln(4)
    pdf.heading(tr.t("pdf.by_time_of_day"))
    _period_table(pdf, ctx, tr)
    if category_png is not None:
        pdf.ln(4)
        title = tr.t("pdf.distribution", scheme=tr.scheme_name(analysis.scheme))
        pdf.chart_heading(title, category_png)
        height = pdf.png(category_png, pdf.epw)
        pdf.set_y(pdf.get_y() + height + 2)


def _overview_overflow(ctx: ReportContext, tr: Translator, category_png: bytes | None) -> float:
    """How many mm of the overview (with the default trend height) do not fit on A4.

    The overview is laid out on a very tall probe page, so nothing breaks to a new page.
    """
    probe = _ReportPDF(tr, "", "", page_format=(210, 3 * A4_HEIGHT_MM))
    probe.add_page()
    trend_mm = BRIEF_TREND_HEIGHT_IN * MM_PER_IN
    _overview_content(probe, ctx, tr, category_png, trend_height_mm=trend_mm)
    available = A4_HEIGHT_MM - probe.t_margin - probe.b_margin
    return max(0.0, probe.get_y() - probe.t_margin - available)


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


def _details(pdf: _ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    analysis = ctx.analysis
    pdf.add_page()
    pdf.heading(tr.t("pdf.details"))
    _bold_note(pdf, ctx, tr)
    pdf.set_font(FONT, "", 7.5)
    # The lines between days: the table draws cell borders with the current line style.
    pdf.set_draw_color(*_rgb(DAY_RULE))
    pdf.set_line_width(DAY_RULE_MM)
    with pdf.table(
        col_widths=_mark_widths(pdf, (31, 10, 10, 13, 52, 24, 40)),
        headings_style=pdf.table_heading_style(),
        borders_layout="NONE",
        text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "LEFT", "LEFT", "LEFT"),
        line_height=4.4,
        padding=(0.7, 1.5),
    ) as table:
        _heading_row(
            table,
            [
                tr.t("pdf.date_time"),
                tr.t("pdf.sys"),
                tr.t("pdf.dia"),
                tr.t("pdf.pulse"),
                tr.t("pdf.category"),
                tr.t("pdf.detections"),
                tr.t("pdf.notes"),
            ],
        )
        # Date and time in the regular weight like the readings (bold "14:30" does not fit).
        event_style = FontFace(family=FONT, color=EVENT_INK, fill_color=EVENT_FILL)
        event_text_style = FontFace(family=FONT, emphasis="B")
        readings = zip(analysis.readings, analysis.reading_categories, strict=True)
        index = -1  # reading rows alternate light and dark grey; event rows are blue
        previous_day: date | None = None
        for item in _with_events(readings, ctx.events):
            if isinstance(item, _EventRow):
                event = item.event
                row = table.row(style=event_style)
                _mark(row)
                when = tr.datetime(event.moment) if event.time else tr.date(event.day)
                row.cell(when)
                text = tr.t("pdf.event_row", number=item.number, description=event.description)
                row.cell(text, colspan=6, align="LEFT", style=event_text_style)
                previous_day = _line_on_new_day(row, event.day, previous_day)
                continue
            reading, category = item
            index += 1
            row = table.row(style=_stripe(index))
            _mark(row, category)
            row.cell(tr.datetime(reading.timestamp))
            _value_cells(row, ctx, reading.systolic, reading.diastolic, reading.pulse)
            row.cell(tr.category(analysis.scheme, category))
            row.cell(_detections(tr, reading), style=FontFace(family=FONT, color=AFIB_INK))
            row.cell(_notes(tr, reading))
            previous_day = _line_on_new_day(row, reading.day, previous_day)
            if ctx.show_truread_individual and reading.kind is MeasurementKind.AVERAGE:
                # Indented so that the times line up with the time of the average above.
                indent = _sub_row_indent(pdf, tr.date(reading.timestamp) + " ", "↳ ")
                for part in reading.components:
                    sub = table.row(style=_stripe(index, color=INK_SECONDARY, size_pt=7))
                    _mark(sub)
                    sub.cell(f"↳ {tr.time(part.timestamp)}", padding=(0.7, 1.5, 0.7, indent))
                    _value_cells(sub, ctx, part.systolic, part.diastolic, part.pulse)
                    sub.cell("")
                    sub.cell(_detections(tr, part))
                    sub.cell(tr.t("pdf.truread_single"))
    pdf.reset_lines()


# --------------------------------------------------------------------------- entry point


def output_filename(start: date, end: date, language: str, layout: str = "full") -> str:
    suffix = "_brief" if layout == "brief" else ""
    return f"bp_report_{start.isoformat()}_{end.isoformat()}_{language}{suffix}.pdf"


def render_pdf(ctx: ReportContext, tr: Translator, path: Path) -> Path:
    """Render the report to ``path`` and return it."""
    period = f"{tr.date(ctx.period_start)} – {tr.date(ctx.period_end)}"
    header = " · ".join(part for part in (tr.t("report.title"), ctx.patient.name, period) if part)
    footer = tr.t("pdf.footer", date=tr.datetime(ctx.generated), url=__url__, version=__version__)
    pdf = _ReportPDF(tr, header, footer)
    title = f"{tr.t('report.title')} – {period}"
    if ctx.layout == "brief":
        title += f" ({tr.t('report.brief')})"
    pdf.set_title(title)
    pdf.set_creator(f"omron-bp-report {__version__}")
    pdf.set_lang(tr.language)
    if ctx.patient.name:
        pdf.set_subject(ctx.patient.name)
    pdf.add_page()

    if ctx.layout == "brief":
        # A fixed two-page layout; [report.sections] applies to the full layout only.
        _summary(pdf, ctx, tr)
        _overview(pdf, ctx, tr)
    else:
        sections = ctx.sections
        if sections.get("summary", True):
            _summary(pdf, ctx, tr)
        else:
            pdf.set_font(FONT, "B", 20)
            pdf.cell(0, 10, tr.t("report.title"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if sections.get("charts", True):
            _charts(pdf, ctx, tr)
        if sections.get("analysis", True):
            _analysis(pdf, ctx, tr)
        if sections.get("details", True):
            _details(pdf, ctx, tr)

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path
