"""What the renderer needs to know about a report, besides the translator."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from omron_bp_report.analysis import Analysis
from omron_bp_report.models import Event, Limits, Patient
from omron_bp_report.report.templates import FULL, Template


@dataclass(slots=True)
class ReportContext:
    """Everything the renderer needs besides the translator."""

    analysis: Analysis
    patient: Patient
    age: int | None
    devices: Sequence[str]
    period_start: date
    period_end: date
    truread_mode: str = "average"
    show_truread_individual: bool = False
    template: Template = FULL
    events: Sequence[Event] = ()  # events within the report period, sorted by date
    before_after_days: int = 7  # the before_after module compares this many days
    limits: Limits = field(default_factory=Limits)  # with the scheme: which values are bold
    generated: datetime = field(default_factory=datetime.now)
