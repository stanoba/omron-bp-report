"""The PDF document: page furniture, building blocks and table helpers (fpdf2, A4 portrait).

Text uses DejaVu Sans, which ships with matplotlib and covers Slovak diacritics.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from pathlib import Path

import matplotlib
from fpdf import FPDF, FontFace
from fpdf.enums import XPos, YPos
from fpdf.table import Row, Table

from omron_bp_report import __url__
from omron_bp_report.classification import Category
from omron_bp_report.i18n import Translator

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
AFIB_INK = "#B42318"  # dark red for AFib text, readable on both row greys
EVENT_FILL = "#D3E5FA"  # event rows in the detailed readings: light blue, bold dark blue text
EVENT_INK = "#0B3F7F"
DAY_RULE = "#595959"  # the thin line between days in the detailed readings
DAY_RULE_MM = 0.25
MARK_MM = 2.2  # the line in the category colour at the start of a table row

HEADING_MM = 10.5  # height of ReportPDF.heading() including the space after it
A4_HEIGHT_MM = 297
MM_PER_IN = 25.4

BOLD = FontFace(emphasis="B")


def rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def png_size(data: bytes) -> tuple[int, int]:
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class ReportPDF(FPDF):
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
        self.set_draw_color(*rgb(RULE))
        self.set_line_width(0.2)

    # ----------------------------------------------------------------- page furniture

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font(FONT, "", 7.5)
        self.set_text_color(*rgb(INK_SECONDARY))
        self.set_xy(self.l_margin, 8)
        self.cell(self.epw, 4, self.header_text, align="L")
        # In its own graphics state: a table breaking to a new page keeps its line style.
        with self.local_context(draw_color=rgb(RULE), line_width=0.2):
            self.line(self.l_margin, 13, self.l_margin + self.epw, 13)
        self.set_xy(self.l_margin, self.t_margin)
        self.set_text_color(*rgb(INK))

    def footer(self) -> None:
        self.set_y(-11)
        self.set_font(FONT, "", 7)
        self.set_text_color(*rgb(INK_SECONDARY))
        # The project URL inside the footer text is a clickable link.
        head, url, tail = self.footer_text.partition(__url__)
        self.write(4, head)
        if url:
            self.write(4, url, link=url)
        self.write(4, tail)
        self.set_x(self.l_margin)
        self.cell(0, 4, self.tr.t("pdf.page", page=self.page_no(), total="{nb}"), align="R")
        self.set_text_color(*rgb(INK))

    # ----------------------------------------------------------------- building blocks

    def ensure_space(self, height: float) -> None:
        if self.get_y() + height > self.page_break_trigger:
            self.add_page()

    def heading(self, text: str, space_after: float = 3) -> None:
        self.ensure_space(30)
        self.set_font(FONT, "B", 12)
        self.set_text_color(*rgb(INK))
        self.cell(0, 7, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*rgb(ACCENT))
        self.set_line_width(0.6)
        y = self.get_y() + 0.5
        self.line(self.l_margin, y, self.l_margin + 18, y)
        self.reset_lines()
        self.set_y(y + space_after)

    def subheading(self, text: str) -> None:
        self.ensure_space(20)
        self.set_font(FONT, "B", 9.5)
        self.set_text_color(*rgb(INK))
        self.cell(0, 6, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def paragraph(self, text: str, size: float = 7.5, color: str = INK_SECONDARY) -> None:
        self.set_font(FONT, "", size)
        self.set_text_color(*rgb(color))
        self.multi_cell(0, size * 0.5, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(*rgb(INK))

    def chart_heading(self, text: str, png: bytes) -> None:
        """A heading that always lands on the same page as the chart below it."""
        px_w, px_h = png_size(png)
        self.ensure_space(HEADING_MM + self.epw * px_h / px_w)
        self.heading(text)

    def png(self, data: bytes, width: float, x: float | None = None) -> float:
        """Place a PNG at the current position; returns its height in mm."""
        px_w, px_h = png_size(data)
        height = width * px_h / px_w
        self.ensure_space(height)
        self.image(data, x=x if x is not None else self.l_margin, y=self.get_y(), w=width, h=height)
        return height

    def badge(self, x: float, y: float, text: str, category: Category, size: float = 7.5) -> None:
        self.set_font(FONT, "B", size)
        width = self.get_string_width(text) + 4
        self.set_fill_color(*rgb(category.color))
        self.rect(x, y, width, size * 0.6, style="F", round_corners=True, corner_radius=1)
        self.set_text_color(*rgb(category.text_color))
        self.set_xy(x, y)
        self.cell(width, size * 0.6, text, align="C")
        self.set_text_color(*rgb(INK))

    def table_heading_style(self) -> FontFace:
        return FontFace(family=FONT, emphasis="B", color=HEADING_INK, fill_color=HEADING_FILL)


# ------------------------------------------------------------------------- table helpers


def stripe(index: int, **style) -> FontFace:
    """Row style: light and dark grey backgrounds alternate (index counted from 0)."""
    return FontFace(fill_color=ROW_LIGHT if index % 2 == 0 else ROW_DARK, **style)


def mark_widths(pdf: FPDF, widths: Sequence[float]) -> tuple[float, ...]:
    """Column widths with a first column MARK_MM wide for the category mark.

    Without a table width, fpdf2 shares the page width among the columns in proportion
    to their widths; the others keep their proportions and lose MARK_MM between them.
    """
    total = sum(widths)
    return (total * MARK_MM / (pdf.epw - MARK_MM), *widths)


def mark(row: Row, category: Category | None = None) -> None:
    """The first cell of a row: a thin line in the category colour, or empty."""
    style = FontFace(fill_color=category.color) if category else None
    row.cell("", padding=(0, 0), style=style)


def heading_row(table: Table, titles: Sequence[str]) -> None:
    """The heading row of a table with a category mark column."""
    row = table.row()
    mark(row)
    for title in titles:
        row.cell(title)
