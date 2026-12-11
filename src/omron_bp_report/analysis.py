"""Statistics for the report.

All averages shown in the report are rounded half-up (66.5 → 67), like the
OMRON connect app, not with Python's round-half-to-even.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal

from omron_bp_report.classification import Category, Scheme
from omron_bp_report.models import Reading
from omron_bp_report.targets import TargetPosition, TargetRange


def round_half_up(value: float, digits: int = 0) -> int | float:
    quantum = Decimal(1).scaleb(-digits)
    rounded = Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    return int(rounded) if digits == 0 else float(rounded)


@dataclass(frozen=True, slots=True)
class Period:
    """A time-of-day window. ``start``/``end`` are minutes since midnight (end 1440 = 24:00).

    A period may wrap past midnight (e.g. 22:00–06:00).
    """

    key: str
    start: int
    end: int
    labels: Mapping[str, str] = field(default_factory=dict)

    def contains(self, moment: time) -> bool:
        minute = moment.hour * 60 + moment.minute
        if self.start < self.end:
            return self.start <= minute < self.end
        return minute >= self.start or minute < self.end

    @staticmethod
    def format_minutes(minutes: int) -> str:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    @property
    def span(self) -> str:
        return f"{self.format_minutes(self.start)}–{self.format_minutes(self.end)}"


DEFAULT_PERIODS = (
    Period("night", 0, 360),
    Period("morning", 360, 720),
    Period("afternoon", 720, 1080),
    Period("evening", 1080, 1440),
)


@dataclass(frozen=True, slots=True)
class Stat:
    n: int
    min: float
    max: float
    mean: float
    sd: float | None

    @property
    def mean_rounded(self) -> int:
        return int(round_half_up(self.mean))


def describe(values: Iterable[float | None]) -> Stat | None:
    data = [v for v in values if v is not None]
    if not data:
        return None
    return Stat(
        n=len(data),
        min=min(data),
        max=max(data),
        mean=statistics.fmean(data),
        sd=statistics.stdev(data) if len(data) > 1 else None,
    )


@dataclass(frozen=True, slots=True)
class GroupStats:
    count: int
    systolic: Stat | None
    diastolic: Stat | None
    pulse: Stat | None
    afib: int = 0
    irregular_heartbeat: int = 0

    @classmethod
    def of(cls, readings: Sequence[Reading]) -> GroupStats:
        return cls(
            count=len(readings),
            systolic=describe(r.systolic for r in readings),
            diastolic=describe(r.diastolic for r in readings),
            pulse=describe(r.pulse for r in readings),
            afib=sum(r.possible_afib for r in readings),
            irregular_heartbeat=sum(r.irregular_heartbeat for r in readings),
        )


@dataclass(frozen=True, slots=True)
class Summary:
    count: int
    day_count: int
    first: datetime
    last: datetime
    systolic: Stat
    diastolic: Stat
    pulse: Stat | None
    pulse_pressure: Stat
    mean_arterial: Stat
    mean_category: Category
    afib: int
    irregular_heartbeat: int
    body_movement: int
    above_home: int
    target: Mapping[TargetPosition, int]

    @property
    def mean_systolic(self) -> int:
        return self.systolic.mean_rounded

    @property
    def mean_diastolic(self) -> int:
        return self.diastolic.mean_rounded


@dataclass(slots=True)
class Analysis:
    readings: list[Reading]
    scheme: Scheme
    target: TargetRange
    home_systolic: int
    home_diastolic: int
    summary: Summary
    categories: list[tuple[Category, int]]
    reading_categories: list[Category]
    periods: list[tuple[Period, GroupStats]]
    days: list[tuple[date, GroupStats]]
    weekdays: list[GroupStats]
    """Seven entries, Monday first."""

    def percent(self, count: int) -> float:
        return 100.0 * count / self.summary.count if self.summary.count else 0.0

    def is_above_home(self, reading: Reading) -> bool:
        return reading.systolic >= self.home_systolic or reading.diastolic >= self.home_diastolic


def analyze(
    readings: Sequence[Reading],
    scheme: Scheme,
    target: TargetRange,
    home_systolic: int = 135,
    home_diastolic: int = 85,
    periods: Sequence[Period] = DEFAULT_PERIODS,
) -> Analysis:
    """Compute every statistic shown in the report. ``readings`` must not be empty."""
    if not readings:
        raise ValueError("no readings to analyze")
    readings = sorted(readings, key=lambda r: r.timestamp)

    systolic = describe(r.systolic for r in readings)
    diastolic = describe(r.diastolic for r in readings)
    assert systolic is not None and diastolic is not None

    positions = [target.position(r.systolic, r.diastolic) for r in readings]
    summary = Summary(
        count=len(readings),
        day_count=len({r.day for r in readings}),
        first=readings[0].timestamp,
        last=readings[-1].timestamp,
        systolic=systolic,
        diastolic=diastolic,
        pulse=describe(r.pulse for r in readings),
        pulse_pressure=describe(r.pulse_pressure for r in readings),  # type: ignore[arg-type]
        mean_arterial=describe(r.mean_arterial_pressure for r in readings),  # type: ignore[arg-type]
        mean_category=scheme.classify(systolic.mean_rounded, diastolic.mean_rounded),
        afib=sum(r.possible_afib for r in readings),
        irregular_heartbeat=sum(r.irregular_heartbeat for r in readings),
        body_movement=sum(r.body_movement for r in readings),
        above_home=sum(
            r.systolic >= home_systolic or r.diastolic >= home_diastolic for r in readings
        ),
        target={p: positions.count(p) for p in TargetPosition},
    )

    reading_categories = [scheme.classify(r.systolic, r.diastolic) for r in readings]
    categories = [
        (category, sum(1 for c in reading_categories if c is category))
        for category in scheme.categories
    ]

    by_day: dict[date, list[Reading]] = {}
    for reading in readings:
        by_day.setdefault(reading.day, []).append(reading)

    return Analysis(
        readings=list(readings),
        scheme=scheme,
        target=target,
        home_systolic=home_systolic,
        home_diastolic=home_diastolic,
        summary=summary,
        categories=categories,
        reading_categories=reading_categories,
        periods=[
            (period, GroupStats.of([r for r in readings if period.contains(r.timestamp.time())]))
            for period in periods
        ],
        days=[(day, GroupStats.of(items)) for day, items in sorted(by_day.items())],
        weekdays=[
            GroupStats.of([r for r in readings if r.timestamp.weekday() == weekday])
            for weekday in range(7)
        ],
    )
