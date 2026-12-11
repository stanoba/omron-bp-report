"""Blood pressure classification schemes.

A scheme is an ordered list of categories, from the lowest to the most severe.
Each category has lower bounds (inclusive) for systolic and diastolic pressure.
A reading falls into the **most severe category whose systolic OR diastolic
bound it reaches**. That is the "and/or" rule of the ESH/ESC and AHA tables:
120/85 is High normal (ESH) because of the diastolic value.

A category with ``dia_below`` set uses an AND rule instead: ``systolic >= sys_from``
and ``diastolic < dia_below``. It is used for isolated systolic hypertension. Such
a category is listed last, so it takes precedence when it matches (this is also
how the OMRON connect report counts it: as a separate row).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from omron_bp_report.errors import AppError


@dataclass(frozen=True, slots=True)
class Category:
    key: str
    color: str
    sys_from: int | None = None
    dia_from: int | None = None
    dia_below: int | None = None
    labels: Mapping[str, str] = field(default_factory=dict)
    """Labels per language (only for custom schemes; built-in labels come from the locales)."""

    @property
    def isolated(self) -> bool:
        return self.dia_below is not None

    def matches(self, systolic: int, diastolic: int) -> bool:
        if self.isolated:
            return (
                self.sys_from is not None
                and systolic >= self.sys_from
                and diastolic < (self.dia_below or 0)
            )
        by_sys = self.sys_from is not None and systolic >= self.sys_from
        by_dia = self.dia_from is not None and diastolic >= self.dia_from
        return by_sys or by_dia

    @property
    def text_color(self) -> str:
        """Black or white, whichever reads better on the category colour."""
        r, g, b = (int(self.color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4))

        def linear(c: float) -> float:
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
        return "#000000" if luminance > 0.4 else "#FFFFFF"


@dataclass(frozen=True, slots=True)
class RangeText:
    """Human-readable bounds of a category, e.g. ``120–129`` and/or ``80–84``."""

    systolic: str
    joiner: str  # "and" | "and_or"
    diastolic: str


@dataclass(frozen=True, slots=True)
class Scheme:
    key: str
    categories: tuple[Category, ...]
    normal_categories: int = 1  # how many of the first categories are normal pressure

    @property
    def first_raised(self) -> Category | None:
        """The first category above normal pressure (None if the scheme has none)."""
        if len(self.categories) > self.normal_categories:
            return self.categories[self.normal_categories]
        return None

    @property
    def raised_from(self) -> tuple[int | None, int | None]:
        """The lowest systolic and diastolic values that on their own are above normal."""
        raised = self.categories[self.normal_categories :]
        systolic = [c.sys_from for c in raised if c.sys_from]
        diastolic = [c.dia_from for c in raised if c.dia_from]
        return min(systolic, default=None), min(diastolic, default=None)

    def classify(self, systolic: int, diastolic: int) -> Category:
        result = self.categories[0]
        for category in self.categories[1:]:
            if category.matches(systolic, diastolic):
                result = category
        return result

    def get(self, key: str) -> Category:
        for category in self.categories:
            if category.key == key:
                return category
        raise KeyError(key)

    def range_text(self, category: Category) -> RangeText:
        """Describe the bounds of ``category`` for the classification table."""
        if category.isolated:
            return RangeText(f"≥{category.sys_from}", "and", f"<{category.dia_below}")
        index = self.categories.index(category)
        later = [c for c in self.categories[index + 1 :] if not c.isolated]

        def describe(lower: int | None, attr: str) -> tuple[str, bool]:
            uppers = [
                getattr(c, attr)
                for c in later
                if getattr(c, attr) is not None and getattr(c, attr) > (lower or 0)
            ]
            upper = min(uppers) if uppers else None
            if not lower:  # 0 or None: this category is not reached by this value
                return (f"<{upper}" if upper is not None else "—"), False
            if upper is None:
                return f"≥{lower}", True
            return f"{lower}–{upper - 1}", True

        sys_text, sys_bound = describe(category.sys_from, "sys_from")
        dia_text, dia_bound = describe(category.dia_from, "dia_from")
        return RangeText(sys_text, "and_or" if sys_bound and dia_bound else "and", dia_text)


# --------------------------------------------------------------------------- built-in schemes

ESH_2023 = Scheme(
    key="esh2023",
    categories=(
        Category("optimal", "#00A06B", 0, 0),
        Category("normal", "#006B4A", 120, 80),
        Category("high_normal", "#E0C020", 130, 85),
        Category("grade1", "#F07800", 140, 90),
        Category("grade2", "#C81E1E", 160, 100),
        Category("grade3", "#8B1010", 180, 110),
        Category("isolated_systolic", "#5A0A0A", 140, None, dia_below=90),
    ),
    normal_categories=2,  # optimal and normal; high normal is above normal pressure
)

ESC_2024 = Scheme(
    key="esc2024",
    categories=(
        Category("non_elevated", "#00A06B", 0, 0),
        Category("elevated", "#E0C020", 120, 70),
        Category("hypertension", "#C81E1E", 140, 90),
    ),
)

AHA_2017 = Scheme(
    key="aha2017",
    categories=(
        Category("normal", "#00A06B", 0, 0),
        Category("elevated", "#E0C020", 120, None),
        Category("stage1", "#F07800", 130, 80),
        Category("stage2", "#C81E1E", 140, 90),
        Category("crisis", "#8B1010", 181, 121),
    ),
)

BUILTIN_SCHEMES: dict[str, Scheme] = {s.key: s for s in (ESH_2023, ESC_2024, AHA_2017)}
SCHEME_KEYS = (*BUILTIN_SCHEMES, "custom")


def get_scheme(key: str, custom_categories: tuple[Category, ...] | None = None) -> Scheme:
    """Return a built-in scheme, or the custom one defined in the config."""
    if key == "custom":
        if not custom_categories:
            raise AppError("custom_scheme_missing")
        return Scheme(key="custom", categories=custom_categories)
    try:
        return BUILTIN_SCHEMES[key]
    except KeyError:
        raise AppError("unknown_scheme", value=key, allowed=", ".join(SCHEME_KEYS)) from None
