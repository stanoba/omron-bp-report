"""Configuration file (``config.toml``) loading and validation.

The config holds personal data (patient name, birth date), so ``config.toml`` is
git-ignored; ``config.example.toml`` is the committed template.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from omron_bp_report.analysis import DEFAULT_PERIODS, Period
from omron_bp_report.classification import SCHEME_KEYS, Category
from omron_bp_report.errors import AppError, Issue
from omron_bp_report.i18n import LANGUAGES
from omron_bp_report.models import Event, Limits, Patient
from omron_bp_report.parser import TRUREAD_MODES

DEFAULT_CONFIG_NAME = "config.toml"
SEXES = ("male", "female", "other")
TARGET_MODES = ("auto", "custom")
SECTIONS = ("summary", "charts", "analysis", "details")
LAYOUTS = ("full", "brief")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")


@dataclass(slots=True)
class ReportOptions:
    language: str = "en"
    output_dir: Path = Path("reports")
    classification: str = "esh2023"
    truread: str = "average"
    show_truread_individual: bool = False
    layout: str = "full"
    sections: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(SECTIONS, True))


@dataclass(slots=True)
class TargetOptions:
    mode: str = "auto"
    systolic_min: int | None = None
    systolic_max: int | None = None
    diastolic_min: int | None = None
    diastolic_max: int | None = None

    @property
    def overrides(self) -> dict[str, int | None]:
        return {
            "systolic_min": self.systolic_min,
            "systolic_max": self.systolic_max,
            "diastolic_min": self.diastolic_min,
            "diastolic_max": self.diastolic_max,
        }


@dataclass(slots=True)
class Config:
    patient: Patient = field(default_factory=Patient)
    report: ReportOptions = field(default_factory=ReportOptions)
    home_systolic: int = 135
    home_diastolic: int = 85
    limits: Limits = field(default_factory=Limits)
    targets: TargetOptions = field(default_factory=TargetOptions)
    periods: tuple[Period, ...] = DEFAULT_PERIODS
    custom_categories: tuple[Category, ...] | None = None
    events: tuple[Event, ...] = ()
    path: Path | None = None


class _Table:
    """Typed access to one TOML table; remembers which keys were used."""

    def __init__(self, data: Any, name: str, issues: list[Issue]) -> None:
        if not isinstance(data, dict):
            raise AppError("config_invalid_type", key=name, expected="table")
        self.data = data
        self.name = name
        self.issues = issues
        self.used: set[str] = set()

    def key(self, key: str) -> str:
        return f"{self.name}.{key}" if self.name else key

    def raw(self, key: str) -> Any:
        self.used.add(key)
        return self.data.get(key)

    def str(self, key: str, default: str | None = None, allowed: tuple[str, ...] = ()) -> Any:
        value = self.raw(key)
        if value is None:
            return default
        if not isinstance(value, str):
            raise AppError("config_invalid_type", key=self.key(key), expected="string")
        if allowed and value not in allowed:
            raise AppError(
                "config_invalid_value", key=self.key(key), value=value, allowed=", ".join(allowed)
            )
        return value

    def int(self, key: str, default: int | None = None) -> Any:
        value = self.raw(key)
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, int):
            raise AppError("config_invalid_type", key=self.key(key), expected="integer")
        return value

    def bool(self, key: str, default: bool) -> bool:
        value = self.raw(key)
        if value is None:
            return default
        if not isinstance(value, bool):
            raise AppError("config_invalid_type", key=self.key(key), expected="boolean")
        return value

    def date(self, key: str) -> date | None:
        value = self.raw(key)
        if value is None or isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                pass
        raise AppError("config_invalid_type", key=self.key(key), expected="date")

    def table(self, key: str) -> _Table:
        value = self.raw(key)
        return _Table({} if value is None else value, self.key(key), self.issues)

    def labels(self, key: str) -> dict[str, str]:
        """A label given as a string (all languages) or as a table ``{ en = ..., sk = ... }``."""
        value = self.raw(key)
        if value is None:
            return {}
        if isinstance(value, str):
            return dict.fromkeys(LANGUAGES, value)
        if isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
            return dict(value)
        raise AppError("config_invalid_type", key=self.key(key), expected="label")

    def finish(self) -> None:
        for unknown in sorted(set(self.data) - self.used):
            self.issues.append(Issue("config_unknown_key", {"key": self.key(unknown)}))


def _parse_clock(text: Any, key: str) -> int:
    match = _CLOCK.match(text) if isinstance(text, str) else None
    if match:
        hours, minutes = int(match[1]), int(match[2])
        if (hours < 24 and minutes < 60) or (hours == 24 and minutes == 0):
            return hours * 60 + minutes
    raise AppError("config_invalid_type", key=key, expected="time")


def _list_of_tables(value: Any, key: str) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise AppError("config_invalid_type", key=key, expected="list_of_tables")
    return value


def _parse_periods(root: _Table) -> tuple[Period, ...]:
    section = root.table("time_of_day")
    items = _list_of_tables(section.raw("periods"), "time_of_day.periods")
    section.finish()
    if not items:
        return DEFAULT_PERIODS
    periods = []
    for index, item in enumerate(items):
        table = _Table(item, f"time_of_day.periods[{index}]", root.issues)
        key = table.str("key")
        if not key:
            raise AppError("config_missing_key", key=table.key("key"))
        start = _parse_clock(table.raw("start"), table.key("start"))
        end = _parse_clock(table.raw("end"), table.key("end"))
        periods.append(Period(key, start, end, table.labels("label")))
        table.finish()
    return tuple(periods)


def _parse_events(root: _Table) -> tuple[Event, ...]:
    items = _list_of_tables(root.raw("event"), "event")
    events = []
    for index, item in enumerate(items):
        table = _Table(item, f"event[{index}]", root.issues)
        day = table.date("date")
        if day is None:
            raise AppError("config_missing_key", key=table.key("date"))
        at = _event_time(table.raw("time"), table.key("time"))
        if isinstance(day, datetime):  # a TOML date-time: its time unless `time` is given
            at = at or day.time().replace(second=0, microsecond=0)
            day = day.date()
        description = (table.str("description") or "").strip()
        if not description:
            raise AppError("config_missing_key", key=table.key("description"))
        events.append(Event(day, description, at))
        table.finish()
    return tuple(sorted(events, key=lambda e: e.sort_key))


def _event_time(value: Any, key: str) -> time | None:
    """An optional event time: "HH:MM" or a TOML local time (07:30:00)."""
    if value is None:
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    minutes = _parse_clock(value, key)
    if minutes == 24 * 60:  # "24:00" ends a time-of-day period, but no event happens then
        raise AppError("config_invalid_type", key=key, expected="time")
    return time(minutes // 60, minutes % 60)


def _parse_custom_scheme(root: _Table) -> tuple[Category, ...] | None:
    items = _list_of_tables(root.raw("custom_scheme"), "custom_scheme")
    if not items:
        return None
    categories = []
    for index, item in enumerate(items):
        table = _Table(item, f"custom_scheme[{index}]", root.issues)
        key = table.str("key")
        if not key:
            raise AppError("config_missing_key", key=table.key("key"))
        color = table.str("color", "#888888")
        if not _COLOR.match(color):
            raise AppError("config_invalid_type", key=table.key("color"), expected="color")
        categories.append(
            Category(
                key=key,
                color=color.upper(),
                sys_from=table.int("sys_from"),
                dia_from=table.int("dia_from"),
                dia_below=table.int("dia_below"),
                labels=table.labels("label"),
            )
        )
        table.finish()
    return tuple(categories)


def parse_config(data: Mapping[str, Any], path: Path | None = None) -> tuple[Config, list[Issue]]:
    """Validate a parsed TOML document and build a :class:`Config`."""
    issues: list[Issue] = []
    root = _Table(dict(data), "", issues)

    patient_table = root.table("patient")
    patient = Patient(
        name=patient_table.str("name"),
        birth_date=patient_table.date("birth_date"),
        sex=patient_table.str("sex", allowed=SEXES),
    )
    patient_table.finish()

    report_table = root.table("report")
    sections_table = report_table.table("sections")
    report = ReportOptions(
        language=report_table.str("language", "en", LANGUAGES),
        output_dir=Path(report_table.str("output_dir", "reports")),
        classification=report_table.str("classification", "esh2023", SCHEME_KEYS),
        truread=report_table.str("truread", "average", TRUREAD_MODES),
        show_truread_individual=report_table.bool("show_truread_individual", False),
        layout=report_table.str("layout", "full", LAYOUTS),
        sections={name: sections_table.bool(name, True) for name in SECTIONS},
    )
    sections_table.finish()
    report_table.finish()

    thresholds = root.table("thresholds")
    home_systolic = thresholds.int("home_systolic", 135)
    home_diastolic = thresholds.int("home_diastolic", 85)
    defaults = Limits()
    limits = Limits(
        low_systolic=thresholds.int("low_systolic", defaults.low_systolic),
        low_diastolic=thresholds.int("low_diastolic", defaults.low_diastolic),
        pulse_min=thresholds.int("pulse_min", defaults.pulse_min),
        pulse_max=thresholds.int("pulse_max", defaults.pulse_max),
    )
    if limits.pulse_min >= limits.pulse_max:
        raise AppError(
            "config_not_lower", key=thresholds.key("pulse_min"), other=thresholds.key("pulse_max")
        )
    thresholds.finish()

    targets_table = root.table("targets")
    targets = TargetOptions(
        mode=targets_table.str("mode", "auto", TARGET_MODES),
        systolic_min=targets_table.int("systolic_min"),
        systolic_max=targets_table.int("systolic_max"),
        diastolic_min=targets_table.int("diastolic_min"),
        diastolic_max=targets_table.int("diastolic_max"),
    )
    targets_table.finish()

    config = Config(
        patient=patient,
        report=report,
        home_systolic=home_systolic,
        home_diastolic=home_diastolic,
        limits=limits,
        targets=targets,
        periods=_parse_periods(root),
        custom_categories=_parse_custom_scheme(root),
        events=_parse_events(root),
        path=path,
    )
    root.finish()

    if report.classification == "custom" and not config.custom_categories:
        raise AppError("custom_scheme_missing")
    return config, issues


def load_config(path: Path | None) -> tuple[Config, list[Issue]]:
    """Load ``path``; without a path try ``./config.toml``, else use defaults."""
    if path is None:
        default = Path(DEFAULT_CONFIG_NAME)
        if not default.is_file():
            return Config(), [Issue("config_not_found_defaults")]
        path = default
    elif not path.is_file():
        raise AppError("config_not_found", path=str(path))
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise AppError("config_syntax", path=str(path), reason=str(exc)) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise AppError("config_syntax", path=str(path), reason=str(exc)) from None
    return parse_config(data, path)
