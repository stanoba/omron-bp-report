"""Translations and locale-aware formatting (English, Slovak).

Texts live in ``locales/<language>.toml``. Month names, weekday names and the
decimal separator are part of the locale files, so the output does not depend
on the operating system locale.
"""

from __future__ import annotations

import tomllib
from datetime import date, datetime, time
from functools import cache
from importlib import resources
from typing import TYPE_CHECKING, Any

from omron_bp_report.errors import AppError

if TYPE_CHECKING:
    from omron_bp_report.analysis import Period
    from omron_bp_report.classification import Category, Scheme

LANGUAGES = ("en", "sk")


def _flatten(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{name}."))
        else:
            flat[name] = value
    return flat


@cache
def load_locale(language: str) -> dict[str, Any]:
    """Flattened locale dictionary (``{"report.title": "...", ...}``)."""
    if language not in LANGUAGES:
        raise AppError("unknown_language", value=language, allowed=", ".join(LANGUAGES))
    text = resources.files("omron_bp_report").joinpath("locales", f"{language}.toml")
    return _flatten(tomllib.loads(text.read_text(encoding="utf-8")))


class Translator:
    def __init__(self, language: str) -> None:
        self.language = language
        self._texts = load_locale(language)

    # ----------------------------------------------------------------- texts

    def has(self, key: str) -> bool:
        return key in self._texts

    def t(self, key: str, /, **params: Any) -> str:
        """Translated text for ``key``; the key itself when it is missing."""
        value = self._texts.get(key)
        if not isinstance(value, str):
            return key
        if not params:
            return value
        try:
            return value.format(**params)
        except (KeyError, IndexError, ValueError):
            return value

    def list(self, key: str) -> list[str]:
        value = self._texts.get(key)
        return list(value) if isinstance(value, list) else []

    # ----------------------------------------------------------------- numbers

    def number(self, value: float | None, decimals: int = 0) -> str:
        if value is None:
            return "—"
        from omron_bp_report.analysis import round_half_up

        rounded = round_half_up(value, decimals)
        text = f"{rounded:.{decimals}f}" if decimals else str(int(rounded))
        return text.replace(".", self.t("format.decimal_separator"))

    def percent(self, value: float, decimals: int = 0) -> str:
        return self.t("format.percent", value=self.number(value, decimals))

    # ----------------------------------------------------------------- dates

    def _date_parts(self, day: date) -> dict[str, Any]:
        return {
            "day": day.day,
            "day2": f"{day.day:02d}",
            "month": day.month,
            "month2": f"{day.month:02d}",
            "mon": self.list("format.months_short")[day.month - 1],
            "year": day.year,
        }

    def date(self, day: date | datetime) -> str:
        day = day.date() if isinstance(day, datetime) else day
        return self.t("format.date", **self._date_parts(day))

    def date_short(self, day: date | datetime) -> str:
        day = day.date() if isinstance(day, datetime) else day
        return self.t("format.date_short", **self._date_parts(day))

    def time(self, moment: time | datetime) -> str:
        return moment.strftime("%H:%M")

    def datetime(self, moment: datetime) -> str:
        return f"{self.date(moment)} {self.time(moment)}"

    def weekday(self, index: int) -> str:
        return self.list("format.weekdays")[index]

    def weekday_short(self, index: int) -> str:
        return self.list("format.weekdays_short")[index]

    # ----------------------------------------------------------------- domain labels

    def category(self, scheme: Scheme, category: Category) -> str:
        if category.labels:
            return category.labels.get(self.language) or next(iter(category.labels.values()))
        key = f"category.{scheme.key}.{category.key}"
        return self.t(key) if self.has(key) else category.key

    def scheme_name(self, scheme: Scheme) -> str:
        key = f"scheme.{scheme.key}"
        return self.t(key) if self.has(key) else scheme.key

    def period(self, period: Period) -> str:
        if period.labels:
            return period.labels.get(self.language) or next(iter(period.labels.values()))
        key = f"period.{period.key}"
        return self.t(key) if self.has(key) else period.key

    def sex(self, value: str | None) -> str:
        return self.t(f"sex.{value}") if value else "—"
