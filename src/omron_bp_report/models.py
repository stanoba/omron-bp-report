"""Core data structures."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as clock_time
from enum import StrEnum


class MeasurementKind(StrEnum):
    """How a CSV row was measured, based on the ``TruRead`` column."""

    SINGLE = "single"  # ordinary single measurement ("-" in the CSV)
    TRUREAD = "truread"  # one of the automatic TruRead measurements ("TruRead")
    AVERAGE = "average"  # device-computed average of a TruRead series ("Average")


@dataclass(slots=True)
class Reading:
    """One blood pressure reading (a CSV row, or a TruRead average with its components)."""

    timestamp: datetime
    systolic: int
    diastolic: int
    pulse: int | None = None
    kind: MeasurementKind = MeasurementKind.SINGLE
    possible_afib: bool = False
    irregular_heartbeat: bool = False
    body_movement: bool = False
    cuff_wrap: str | None = None
    positioning: str | None = None
    measurement_mode: str | None = None
    symptoms: str | None = None
    consumed: str | None = None
    notes: str | None = None
    device: str | None = None
    source: str | None = None
    line: int | None = None
    components: list[Reading] = field(default_factory=list)

    @property
    def day(self) -> date:
        return self.timestamp.date()

    @property
    def pulse_pressure(self) -> int:
        return self.systolic - self.diastolic

    @property
    def mean_arterial_pressure(self) -> float:
        return self.diastolic + (self.systolic - self.diastolic) / 3

    @property
    def dedup_key(self) -> tuple:
        return (self.timestamp, self.systolic, self.diastolic, self.pulse, self.kind)

    @property
    def has_detection(self) -> bool:
        return self.possible_afib or self.irregular_heartbeat or self.body_movement


@dataclass(frozen=True, slots=True)
class Limits:
    """Below these blood pressure values, or with a pulse outside pulse_min..pulse_max, a
    value is shown in bold in the report tables (from ``[thresholds]`` in the config)."""

    low_systolic: int = 90
    low_diastolic: int = 60
    pulse_min: int = 60
    pulse_max: int = 100


@dataclass(frozen=True, slots=True)
class Medication:
    """A medicine the patient takes (``[[medication]]`` in the config)."""

    name: str
    dose: str | None = None  # free text, e.g. "1/2 tablet" or "1-0-1"
    times: tuple[clock_time, ...] = ()
    # A blood pressure medicine: the low_pressure module counts the time from it.
    blood_pressure: bool = False


@dataclass(slots=True)
class Patient:
    """Patient details shown in the report header (from the config file)."""

    name: str | None = None
    birth_date: date | None = None
    sex: str | None = None  # "male" | "female" | "other"
    medications: tuple[Medication, ...] = ()

    @property
    def medication_times(self) -> tuple[clock_time, ...]:
        """When the blood pressure medicines are taken every day, in order."""
        return tuple(sorted({t for m in self.medications if m.blood_pressure for t in m.times}))

    def age_on(self, day: date) -> int | None:
        """Age in completed years on ``day`` (None when the birth date is unknown)."""
        if self.birth_date is None:
            return None
        before_birthday = (day.month, day.day) < (self.birth_date.month, self.birth_date.day)
        return day.year - self.birth_date.year - int(before_birthday)


@dataclass(frozen=True, slots=True)
class Event:
    """Something that may affect blood pressure, such as a medication change or an illness.

    Events come from ``[[event]]`` entries in the config file. Without a time, an event
    belongs to the start of its day.
    """

    day: date
    description: str
    time: clock_time | None = None

    @property
    def moment(self) -> datetime:
        """When the event happened: its time, or else the start of its day."""
        return datetime.combine(self.day, self.time or clock_time.min)

    @property
    def sort_key(self) -> tuple[datetime, bool]:
        """Chronological; an event without a time comes before one at 00:00."""
        return self.moment, self.time is not None


def events_between(events: Iterable[Event], start: date, end: date) -> list[Event]:
    """Events from ``start`` to ``end`` (both inclusive), sorted by date and time."""
    return sorted((e for e in events if start <= e.day <= end), key=lambda e: e.sort_key)
