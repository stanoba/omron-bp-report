"""Report templates: which modules a report has, in which order, and where pages start."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from omron_bp_report.i18n import Translator

NEW_PAGE = "new_page"

# The modules of report.modules, in the order of the README.
MODULE_NAMES = (
    "patient",
    "statistics",
    "variability",
    "classification",
    "notes",
    "trend",
    "categories",
    "before_after",
    "low_pressure",
    "time_of_day",
    "day_charts",
    "weekdays",
    "daily",
    "pulse",
    "arrhythmia",
    "details",
)


@dataclass(frozen=True, slots=True)
class Template:
    """A report made of modules (``report.modules``), in order.

    ``NEW_PAGE`` among the modules starts a new page. The modules between two of them are
    a page group, which may also run over several pages. A compact template saves space:
    its charts start lower, a page group that runs over one page may leave out optional
    modules, and the note on bold values is not repeated.
    """

    key: str
    modules: tuple[str, ...]
    compact: bool = False
    # Shown after the period on page 1: a text per language (from the config), or else
    # the translation of subtitle_key (built-in templates).
    subtitle: Mapping[str, str] | None = None
    subtitle_key: str | None = None

    @property
    def pages(self) -> tuple[tuple[str, ...], ...]:
        """The page groups, without empty ones (so a page never holds only the title)."""
        pages: list[tuple[str, ...]] = []
        current: list[str] = []
        for key in (*self.modules, NEW_PAGE):
            if key != NEW_PAGE:
                current.append(key)
            elif current:
                pages.append(tuple(current))
                current = []
        return tuple(pages)

    def has(self, key: str) -> bool:
        return key in self.modules

    def subtitle_text(self, tr: Translator) -> str:
        if self.subtitle is not None:
            return self.subtitle.get(tr.language) or next(iter(self.subtitle.values()), "")
        return tr.t(self.subtitle_key) if self.subtitle_key else ""


SUMMARY_MODULES = ("patient", "statistics", "classification", "notes")

FULL = Template(
    "full",
    (
        *SUMMARY_MODULES,
        NEW_PAGE,
        "trend",
        "categories",
        NEW_PAGE,
        "time_of_day",
        "day_charts",
        "weekdays",
        "daily",
        NEW_PAGE,
        "details",
    ),
)

# Exactly two pages: the summary, and the trend with the time of day and the categories.
BRIEF = Template(
    "brief",
    (*SUMMARY_MODULES, NEW_PAGE, "trend", "time_of_day", "categories"),
    compact=True,
    subtitle_key="report.brief",
)

BUILTIN_TEMPLATES = {FULL.key: FULL, BRIEF.key: BRIEF}

# The modules of the full template that each [report.sections] switch stands for.
SECTION_MODULES = {
    "summary": SUMMARY_MODULES,
    "charts": ("trend", "categories"),
    "analysis": ("time_of_day", "day_charts", "weekdays", "daily"),
    "details": ("details",),
}


def without_sections(template: Template, sections: Mapping[str, bool]) -> Template:
    """``template`` without the modules of the sections that are switched off."""
    off = {key for name, on in sections.items() if not on for key in SECTION_MODULES[name]}
    return replace(template, modules=tuple(key for key in template.modules if key not in off))
