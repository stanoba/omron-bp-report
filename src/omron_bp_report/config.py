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
from omron_bp_report.models import Event, Limits, Medication, Patient
from omron_bp_report.parser import TRUREAD_MODES
from omron_bp_report.report.templates import (
    BUILTIN_TEMPLATES,
    FULL,
    MODULE_NAMES,
    NEW_PAGE,
    Template,
    without_sections,
)

DEFAULT_CONFIG_NAME = "config.toml"
SEXES = ("male", "female", "other")
TARGET_MODES = ("auto", "custom")
SECTIONS = ("summary", "charts", "analysis", "details")
LAYOUTS = tuple(BUILTIN_TEMPLATES)  # the allowed values of the older report.layout
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_TEMPLATE_NAME = re.compile(r"^[\w-]+$")  # also a part of the PDF file name
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")


@dataclass(slots=True)
class ReportOptions:
    language: str = "en"
    output_dir: Path = Path("reports")
    classification: str = "esh2023"
    truread: str = "average"
    show_truread_individual: bool = False
    template: str = FULL.key
    before_after_days: int = 7
    sections: dict[str, bool] = field(default_factory=lambda: dict.fromkeys(SECTIONS, True))
    encrypt: bool = False  # protect the PDF with the password
    password: str | None = field(default=None, repr=False)

    @property
    def pdf_password(self) -> str | None:
        """The password of the PDF, or None when it is not protected."""
        return self.password if self.encrypt else None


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
    templates: dict[str, Template] = field(default_factory=lambda: dict(BUILTIN_TEMPLATES))
    path: Path | None = None

    def template(self, name: str | None = None) -> Template:
        """The template ``name`` (default: report.template); [report.sections] switch off
        modules of the full template."""
        name = name or self.report.template
        template = self.templates.get(name)
        if template is None:
            raise AppError("unknown_template", value=name, allowed=", ".join(self.templates))
        if name == FULL.key:
            template = without_sections(template, self.report.sections)
        return template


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


def _parse_medications(root: _Table) -> tuple[Medication, ...]:
    """The [[medication]] tables, in their order."""
    items = _list_of_tables(root.raw("medication"), "medication")
    medications = []
    for index, item in enumerate(items):
        table = _Table(item, f"medication[{index}]", root.issues)
        name = (table.str("name") or "").strip()
        if not name:
            raise AppError("config_missing_key", key=table.key("name"))
        dose = (table.str("dose") or "").strip() or None
        medications.append(
            Medication(
                name,
                dose,
                _time_list(table, "times"),
                table.bool("blood_pressure", False),
            )
        )
        table.finish()
    return tuple(medications)


def _time_list(table: _Table, name: str) -> tuple[time, ...]:
    """A list of times of day ("HH:MM" or TOML local times), in order, without repeats."""
    value = table.raw(name)
    key = table.key(name)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise AppError("config_invalid_type", key=key, expected="list_of_times")
    times = {_event_time(item, f"{key}[{index}]") for index, item in enumerate(value)}
    return tuple(sorted(times))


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


def _parse_templates(root: _Table) -> dict[str, Template]:
    """The built-in templates, replaced or completed by the [template.NAME] tables."""
    section = root.table("template")
    templates = dict(BUILTIN_TEMPLATES)
    for name in list(section.data):
        table = section.table(name)
        if not _TEMPLATE_NAME.match(name):
            raise AppError("config_invalid_name", key=table.name)
        base = templates.get(name)  # full or brief: the keys left out keep their values
        modules = _template_modules(table, base)
        subtitle = table.labels("subtitle") if table.raw("subtitle") is not None else None
        templates[name] = Template(
            key=name,
            modules=modules,
            compact=table.bool("compact", base.compact if base else False),
            subtitle=subtitle if subtitle is not None else (base.subtitle if base else None),
            subtitle_key=None if subtitle is not None or base is None else base.subtitle_key,
        )
        table.finish()
    section.finish()
    return templates


def _template_modules(table: _Table, base: Template | None) -> tuple[str, ...]:
    value = table.raw("modules")
    key = table.key("modules")
    if value is None:
        if base is None:
            raise AppError("config_missing_key", key=key)
        return base.modules
    if (
        not isinstance(value, list)
        or not all(isinstance(item, str) for item in value)
        or all(item == NEW_PAGE for item in value)
    ):
        raise AppError("config_invalid_type", key=key, expected="list_of_modules")
    allowed = (*MODULE_NAMES, NEW_PAGE)
    for item in value:
        if item not in allowed:
            raise AppError("config_invalid_value", key=key, value=item, allowed=", ".join(allowed))
    return tuple(value)


def parse_config(data: Mapping[str, Any], path: Path | None = None) -> tuple[Config, list[Issue]]:
    """Validate a parsed TOML document and build a :class:`Config`."""
    issues: list[Issue] = []
    root = _Table(dict(data), "", issues)

    patient_table = root.table("patient")
    patient = Patient(
        name=patient_table.str("name"),
        birth_date=patient_table.date("birth_date"),
        sex=patient_table.str("sex", allowed=SEXES),
        medications=_parse_medications(root),
    )
    patient_table.finish()

    report_table = root.table("report")
    sections_table = report_table.table("sections")
    template = report_table.str("template")
    layout = report_table.str("layout", FULL.key, LAYOUTS)  # the older name of "template"
    report = ReportOptions(
        language=report_table.str("language", "en", LANGUAGES),
        output_dir=Path(report_table.str("output_dir", "reports")),
        classification=report_table.str("classification", "esh2023", SCHEME_KEYS),
        truread=report_table.str("truread", "average", TRUREAD_MODES),
        show_truread_individual=report_table.bool("show_truread_individual", False),
        template=template or layout,
        before_after_days=report_table.int("before_after_days", 7),
        sections={name: sections_table.bool(name, True) for name in SECTIONS},
        encrypt=report_table.bool("encrypt", False),
        password=report_table.str("password") or None,
    )
    sections_table.finish()
    report_table.finish()
    if report.encrypt and report.password is None:
        raise AppError("config_missing_key", key=report_table.key("password"))
    if report.before_after_days < 1:
        raise AppError(
            "config_invalid_value",
            key=report_table.key("before_after_days"),
            value=report.before_after_days,
            allowed="1, 2, 3, …",
        )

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
        templates=_parse_templates(root),
        path=path,
    )
    root.finish()

    if report.template not in config.templates:
        raise AppError(
            "config_invalid_value",
            key=report_table.key("template"),
            value=report.template,
            allowed=", ".join(config.templates),
        )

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
