"""PDF report renderer (fpdf2, A4 portrait): lays out the modules of a template.

A template (``report.templates``) lists the modules (``report.modules``) and where new
pages start. Page 1 starts with the title; each further page group starts on a new
page, and GAP_MM separates the modules. A page group with a chart that may get lower is
first laid out on a tall probe page; if it runs a little over one page, the chart gets
just low enough for it to fit, or else the spacing gets tighter (see ``_fit``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from fpdf.enums import EncryptionMethod, XPos, YPos

from omron_bp_report import __url__, __version__
from omron_bp_report.i18n import Translator
from omron_bp_report.report.context import ReportContext
from omron_bp_report.report.document import (
    A4_HEIGHT_MM,
    FONT,
    INK,
    INK_SECONDARY,
    ReportPDF,
    rgb,
)
from omron_bp_report.report.modules import MODULES, NOTES, Slot
from omron_bp_report.report.templates import FULL, Template

__all__ = ["ReportContext", "output_filename", "render_pdf"]

GAP_MM = 4  # between two modules
TIGHT_GAP_MM = 1.5  # between two modules of a page group with tight spacing
TIGHT_MAX_MM = 30  # tighter spacing is tried when a page group runs over by at most this
SPARE_MM = 0.5  # left free when a chart gets lower to fit (its height is rounded to pixels)


@dataclass(frozen=True, slots=True)
class _Plan:
    """The modules of a page group as they are rendered."""

    modules: tuple[str, ...]
    heights: Mapping[str, float]  # chart heights (inches) of the modules with a ChartSize
    tight: bool = False  # less space between and in the modules, so that they fit


def _pages(ctx: ReportContext) -> tuple[tuple[str, ...], ...]:
    """The page groups of the template without the modules that have nothing to show."""
    pages = []
    for page in ctx.template.pages:
        kept = tuple(key for key in page if (shown := MODULES[key].shown) is None or shown(ctx))
        if kept:
            pages.append(kept)
    return tuple(pages)


def _note_modules(template: Template, pages: tuple[tuple[str, ...], ...]) -> list[str | None]:
    """For each page group, the module that explains the bold values under its heading.

    The notes module explains them for its page group. Otherwise the first module with
    bold values does, once per page group, and in a compact template only once.
    """
    owners: list[str | None] = []
    explained = False
    for page in pages:
        owner = None
        if NOTES in page:
            explained = True
        elif not (template.compact and explained):
            owner = next((key for key in page if MODULES[key].bold_values), None)
            explained = explained or owner is not None
        owners.append(owner)
    return owners


def _title(pdf: ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """The report title and period at the top of page 1."""
    pdf.set_font(FONT, "B", 20)
    pdf.cell(0, 10, tr.t("report.title"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(FONT, "", 10.5)
    pdf.set_text_color(*rgb(INK_SECONDARY))
    subtitle = f"{tr.date(ctx.period_start)} – {tr.date(ctx.period_end)}"
    if extra := ctx.template.subtitle_text(tr):
        subtitle += f" · {extra}"
    pdf.cell(0, 6, subtitle, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*rgb(INK))
    pdf.ln(3)


def _render_page(
    pdf: ReportPDF,
    ctx: ReportContext,
    tr: Translator,
    number: int,
    plan: _Plan,
    note: str | None,
    cache: dict[tuple[object, ...], bytes],
) -> None:
    """Render page group ``number`` (from 0, which starts with the title)."""
    if number == 0:
        _title(pdf, ctx, tr)
    for index, key in enumerate(plan.modules):
        if index:
            pdf.ln(TIGHT_GAP_MM if plan.tight else GAP_MM)
        slot = Slot(
            template=ctx.template,
            page=plan.modules,
            index=index,
            chart_in=plan.heights.get(key),
            bold_note=key == note,
            tight=plan.tight,
            cache=cache,
        )
        MODULES[key].render(pdf, ctx, tr, slot)


def _excess(
    ctx: ReportContext,
    tr: Translator,
    number: int,
    plan: _Plan,
    note: str | None,
    cache: dict[tuple[object, ...], bytes],
) -> float:
    """How many mm the page group runs over one A4 page (negative: the room left).

    It is laid out on a very tall probe page, so nothing breaks to a new page.
    """
    probe = ReportPDF(tr, "", "", page_format=(210, 3 * A4_HEIGHT_MM))
    probe.add_page()
    _render_page(probe, ctx, tr, number, plan, note, cache)
    if probe.page_no() > 1:
        return math.inf
    return probe.get_y() - (A4_HEIGHT_MM - probe.b_margin)


def _lower(high: _Plan, high_excess: float, low: _Plan, low_excess: float) -> _Plan | None:
    """The chart heights between ``high`` and ``low`` at which the page group just fits.

    The height of the page group changes in proportion to the chart heights; None when
    even ``low`` does not fit.
    """
    if math.isinf(high_excess) or low_excess > -SPARE_MM:
        return None
    share = (high_excess + SPARE_MM) / (high_excess - low_excess)
    heights = {key: h - share * (h - low.heights[key]) for key, h in high.heights.items()}
    return _Plan(high.modules, heights)


def _fit(
    ctx: ReportContext,
    tr: Translator,
    number: int,
    page: tuple[str, ...],
    note: str | None,
    cache: dict[tuple[object, ...], bytes],
) -> _Plan:
    """The modules and chart heights of a page group, so that it fits on one page if it can.

    Its charts start at their usual height. When the page group runs over one page, they
    get lower (down to their comfort height) if that makes it fit; otherwise they stay as
    they are. A compact template then also leaves out its optional modules and lets the
    charts get as low as their minimum. If the page group still runs over by a little,
    tighter spacing may make it fit; else it continues on the next page.
    """
    template = ctx.template
    sizes = {key: size for key in page if (size := MODULES[key].chart) is not None}
    plan = _Plan(page, {key: size.start(template.compact) for key, size in sizes.items()})

    def excess(candidate: _Plan) -> float:
        return _excess(ctx, tr, number, candidate, note, cache)

    over = excess(plan)
    if over <= -SPARE_MM:
        return plan
    if sizes:
        comfort = _Plan(page, {key: size.comfort_in for key, size in sizes.items()})
        fitted = _lower(plan, over, comfort, excess(comfort))
        if fitted is not None:
            return fitted
        if template.compact:
            kept = tuple(key for key in page if not _optional(template, key))
            if kept != page:
                plan = _Plan(kept, plan.heights)
                over = excess(plan)
                if over <= -SPARE_MM:
                    return plan
            low = _Plan(kept, {key: size.min_in for key, size in sizes.items()})
            low_over = excess(low)
            fitted = _lower(plan, over, low, low_over)
            if fitted is not None:
                return fitted
            plan, over = low, low_over
    # Tighter spacing only for a page group that really runs over (no chart to round).
    if not 0 < over <= TIGHT_MAX_MM:
        return plan
    tight = replace(plan, tight=True)
    return tight if excess(tight) <= 0 else plan


def _optional(template: Template, key: str) -> bool:
    """A module that a compact template may leave out."""
    other = MODULES[key].optional_with
    return other is not None and template.has(other)


def _render(pdf: ReportPDF, ctx: ReportContext, tr: Translator) -> None:
    """All page groups of the template, from page 1."""
    pages = _pages(ctx)
    notes = _note_modules(ctx.template, pages)
    cache: dict[tuple[object, ...], bytes] = {}
    pdf.add_page()
    if not pages:
        _title(pdf, ctx, tr)
    for number, page in enumerate(pages):
        plan = _fit(ctx, tr, number, page, notes[number], cache)
        if number:
            pdf.add_page()
        _render_page(pdf, ctx, tr, number, plan, notes[number], cache)


# --------------------------------------------------------------------------- entry point


def output_filename(start: date, end: date, language: str, template: str = FULL.key) -> str:
    """The default file name; another template than full adds its name."""
    suffix = "" if template == FULL.key else f"_{template}"
    return f"bp_report_{start.isoformat()}_{end.isoformat()}_{language}{suffix}.pdf"


def render_pdf(ctx: ReportContext, tr: Translator, path: Path, password: str | None = None) -> Path:
    """Render the report to ``path`` and return it. With ``password``, the PDF opens only
    with it (AES-256; its metadata, such as the patient's name, is encrypted too)."""
    period = f"{tr.date(ctx.period_start)} – {tr.date(ctx.period_end)}"
    header = " · ".join(part for part in (tr.t("report.title"), ctx.patient.name, period) if part)
    footer = tr.t("pdf.footer", date=tr.datetime(ctx.generated), url=__url__, version=__version__)
    pdf = ReportPDF(tr, header, footer)
    title = f"{tr.t('report.title')} – {period}"
    if extra := ctx.template.subtitle_text(tr):
        title += f" ({extra})"
    pdf.set_title(title)
    pdf.set_creator(f"omron-bp-report {__version__}")
    pdf.set_lang(tr.language)
    if ctx.patient.name:
        pdf.set_subject(ctx.patient.name)
    _render(pdf, ctx, tr)
    if password:
        # No limits on printing or copying: the physician may need them, and a reader
        # that ignores them is easy to find. The password opens the report, that is all.
        pdf.set_encryption(
            owner_password=password,
            user_password=password,
            encryption_method=EncryptionMethod.AES_256,
            encrypt_metadata=True,
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path
