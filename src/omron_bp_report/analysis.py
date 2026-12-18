"""Statistics for the report.

All averages shown in the report are rounded half-up (66.5 → 67), like the
OMRON connect app, not with Python's round-half-to-even.
"""

from __future__ import annotations

import statistics
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from omron_bp_report.classification import Category, Scheme
from omron_bp_report.models import Event, Limits, Reading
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


# ------------------------------------------------------------------- before and after events


@dataclass(frozen=True, slots=True)
class Window:
    """The readings from ``start`` (inclusive) to ``end`` (exclusive)."""

    start: datetime
    end: datetime
    stats: GroupStats
    day_count: int  # days with readings

    @property
    def last_day(self) -> date:
        return (self.end - timedelta(microseconds=1)).date()


@dataclass(frozen=True, slots=True)
class EventComparison:
    number: int  # the label of the event in the trend chart (from 1)
    event: Event
    before: Window
    after: Window


def _window(readings: Sequence[Reading], start: datetime, end: datetime) -> Window:
    items = [r for r in readings if start <= r.timestamp < end]
    return Window(start, end, GroupStats.of(items), len({r.day for r in items}))


def compare_events(
    readings: Sequence[Reading],
    events: Sequence[Event],
    days: int,
    period_start: date,
    period_end: date,
) -> list[EventComparison]:
    """For each event, the readings up to ``days`` days before it and up to ``days`` days
    from it on.

    A window ends earlier at another event (one at the same moment does not count) and
    at the edge of the report period, so it shows only this event.
    """
    first = datetime.combine(period_start, time.min)
    after_last = datetime.combine(period_end + timedelta(days=1), time.min)
    moments = sorted({event.moment for event in events})
    span = timedelta(days=days)
    comparisons = []
    for number, event in enumerate(events, start=1):
        moment = event.moment
        previous = max((m for m in moments if m < moment), default=first)
        following = min((m for m in moments if m > moment), default=after_last)
        start = max(moment - span, previous, first)
        end = min(moment + span, following, after_last)
        comparisons.append(
            EventComparison(
                number,
                event,
                before=_window(readings, start, max(start, moment)),
                after=_window(readings, min(moment, end), end),
            )
        )
    return comparisons


# ------------------------------------------------------------------------------ arrhythmia


@dataclass(frozen=True, slots=True)
class Arrhythmia:
    """The readings with a possible AFib, with an irregular heartbeat, and with neither."""

    afib: GroupStats
    irregular_heartbeat: GroupStats
    neither: GroupStats
    afib_days: int
    irregular_heartbeat_days: int
    day_count: int


def arrhythmia(readings: Sequence[Reading]) -> Arrhythmia:
    afib = [r for r in readings if r.possible_afib]
    irregular = [r for r in readings if r.irregular_heartbeat]
    neither = [r for r in readings if not (r.possible_afib or r.irregular_heartbeat)]
    return Arrhythmia(
        afib=GroupStats.of(afib),
        irregular_heartbeat=GroupStats.of(irregular),
        neither=GroupStats.of(neither),
        afib_days=len({r.day for r in afib}),
        irregular_heartbeat_days=len({r.day for r in irregular}),
        day_count=len({r.day for r in readings}),
    )


# ----------------------------------------------------------------------------------- pulse

ELEVATED_PULSE = 80  # a resting heart rate above it is a risk factor in hypertension (ESH)


@dataclass(frozen=True, slots=True)
class PulseBand:
    """The readings with a pulse from ``low`` to ``high`` (both inclusive; None: open)."""

    low: int | None
    high: int | None
    stats: GroupStats
    day_count: int


def pulse_bands(readings: Sequence[Reading], pulse_min: int, pulse_max: int) -> list[PulseBand]:
    """Readings below ``pulse_min``, up to ELEVATED_PULSE, up to ``pulse_max`` and above it.

    The band above ELEVATED_PULSE is left out when the limits do not have it between them.
    """
    if pulse_min <= ELEVATED_PULSE < pulse_max:
        edges = [
            (None, pulse_min - 1),
            (pulse_min, ELEVATED_PULSE),
            (ELEVATED_PULSE + 1, pulse_max),
            (pulse_max + 1, None),
        ]
    else:
        edges = [(None, pulse_min - 1), (pulse_min, pulse_max), (pulse_max + 1, None)]
    bands = []
    for low, high in edges:
        items = [
            r
            for r in readings
            if r.pulse is not None
            and (low is None or r.pulse >= low)
            and (high is None or r.pulse <= high)
        ]
        bands.append(PulseBand(low, high, GroupStats.of(items), len({r.day for r in items})))
    return bands


# ----------------------------------------------------------------------------- variability

HIGH_PULSE_PRESSURE = 60  # mmHg; in older people a sign of stiffer arteries (ESH)
DAILY_SD_MIN_DAYS = 3  # the SD of the daily means needs at least this many days


@dataclass(frozen=True, slots=True)
class Variability:
    systolic_cv: float | None  # coefficient of variation: SD in percent of the mean
    diastolic_cv: float | None
    daily_systolic_sd: float | None  # SD of the daily means: from day to day
    daily_diastolic_sd: float | None
    morning: tuple[Period, GroupStats] | None  # the time-of-day periods "morning" and
    evening: tuple[Period, GroupStats] | None  # "evening", when they have readings
    high_pulse_pressure: int  # readings with a pulse pressure of HIGH_PULSE_PRESSURE or more


def _cv(stat: Stat) -> float | None:
    return 100 * stat.sd / stat.mean if stat.sd is not None and stat.mean else None


def variability(analysis: Analysis) -> Variability:
    summary = analysis.summary
    daily = [stats for _, stats in analysis.days]
    enough = len(daily) >= DAILY_SD_MIN_DAYS

    def daily_sd(values: list[float]) -> float | None:
        return statistics.stdev(values) if enough else None

    periods = {period.key: (period, stats) for period, stats in analysis.periods if stats.count}
    return Variability(
        systolic_cv=_cv(summary.systolic),
        diastolic_cv=_cv(summary.diastolic),
        daily_systolic_sd=daily_sd([s.systolic.mean for s in daily if s.systolic]),
        daily_diastolic_sd=daily_sd([s.diastolic.mean for s in daily if s.diastolic]),
        morning=periods.get("morning"),
        evening=periods.get("evening"),
        high_pulse_pressure=sum(r.pulse_pressure >= HIGH_PULSE_PRESSURE for r in analysis.readings),
    )


# --------------------------------------------------------------------------- low pressure

PRE_DOSE_HOURS = 3  # a reading up to this long before a dose counts as "before the medicine"
DOSE_BAND_HOURS = (2, 4, 8)  # after a dose: 0–2, 2–4, 4–8 and 8 hours or more
DAY_MINUTES = 24 * 60


def is_low(reading: Reading, limits: Limits) -> bool:
    """Systolic or diastolic pressure below the low limits of ``[thresholds]``."""
    return reading.systolic < limits.low_systolic or reading.diastolic < limits.low_diastolic


@dataclass(frozen=True, slots=True)
class DoseBand:
    """A part of the day by the time from a dose of the medicine."""

    at: int  # the minute of the day of the dose
    band: int  # 0: before the dose; 1–4: 0–2, 2–4, 4–8 and 8 hours or more after it
    start: int  # minutes from the dose; negative before it
    end: int


def _pre_dose(interval: int) -> int:
    """Minutes before a dose that count as "before" it, after an ``interval`` since the
    dose before: PRE_DOSE_HOURS, at most half of the interval, in whole hours."""
    return min(PRE_DOSE_HOURS * 60, interval // 2) // 60 * 60


def dose_bands(times: Sequence[time]) -> list[DoseBand]:
    """The parts of the day by the time from the doses ``times``, in the order of the day.

    Each reading belongs to the dose before it, or to the next dose when that is near
    (before it). The bands after a dose end at the next dose.
    """
    doses = sorted({t.hour * 60 + t.minute for t in times})
    edges = (0, *(hours * 60 for hours in DOSE_BAND_HOURS))
    bands = []
    for index, at in enumerate(doses):
        since = (at - doses[index - 1]) % DAY_MINUTES or DAY_MINUTES
        if before := _pre_dose(since):
            bands.append(DoseBand(at, 0, -before, 0))
        interval = (doses[(index + 1) % len(doses)] - at) % DAY_MINUTES or DAY_MINUTES
        after = interval - _pre_dose(interval)
        for band, start in enumerate(edges, start=1):
            if start >= after:
                break
            end = edges[band] if band < len(edges) else after
            bands.append(DoseBand(at, band, start, min(end, after)))
    return bands


def dose_position(moment: datetime | time, bands: Sequence[DoseBand]) -> tuple[int, int]:
    """The index of the band of ``moment`` and the minutes from its dose (negative before
    it)."""
    minute = moment.hour * 60 + moment.minute
    for index, band in enumerate(bands):
        delta = (minute - (band.at + band.start)) % DAY_MINUTES
        if delta < band.end - band.start:
            return index, band.start + delta
    raise ValueError("the bands do not cover the day")


@dataclass(frozen=True, slots=True)
class LowGroup:
    key: int  # the index of a dose band, or of a time-of-day period
    stats: GroupStats
    low: int  # readings with a pressure below the low limits


@dataclass(frozen=True, slots=True)
class TreatmentPart:
    """The readings between two events (moments with events)."""

    events: tuple[int, ...]  # the indexes of the events it starts with; none: the first part
    readings: list[Reading]
    groups: list[LowGroup]  # with readings only, in the order of their keys


def treatment_parts(
    readings: Sequence[Reading],
    events: Sequence[Event],
    limits: Limits,
    times: Sequence[time],
    periods: Sequence[Period],
) -> list[TreatmentPart]:
    """The readings divided by the events, and in each part grouped by the time from the
    medicine (the indexes of ``dose_bands(times)``) or else by the time-of-day ``periods``.

    A reading at the moment of an event belongs to the part after it. Parts without
    readings are left out.
    """
    moments = sorted({event.moment for event in events})
    split: dict[int, list[Reading]] = {}
    for reading in readings:
        split.setdefault(bisect_right(moments, reading.timestamp), []).append(reading)

    bands = dose_bands(times) if times else []

    def key(reading: Reading) -> int | None:
        if bands:
            return dose_position(reading.timestamp, bands)[0]
        at = reading.timestamp.time()
        return next((i for i, period in enumerate(periods) if period.contains(at)), None)

    parts = []
    for index in sorted(split):
        items = split[index]
        grouped: dict[int, list[Reading]] = {}
        for reading in items:
            if (group := key(reading)) is not None:
                grouped.setdefault(group, []).append(reading)
        groups = [
            LowGroup(group, GroupStats.of(rs), sum(is_low(r, limits) for r in rs))
            for group, rs in sorted(grouped.items())
        ]
        starts = (
            tuple(i for i, event in enumerate(events) if event.moment == moments[index - 1])
            if index
            else ()
        )
        parts.append(TreatmentPart(starts, items, groups))
    return parts
