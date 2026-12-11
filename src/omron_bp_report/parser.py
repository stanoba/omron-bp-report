"""Parser for CSV exports from the OMRON connect app.

Format observed in exports from an OMRON M7 Intelli IT AFib (UTF-8, comma separated)::

    Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm),Symptoms,Consumed,TruRead,
    Irregular heartbeat detected,Body Movement,Cuff wrap guide,Positioning Indicator,
    Measurement Mode,Possible AFib,Device,Notes
    16 Jan 2026,17:35,116,71,69,-,-,Average, , , , , ,Detected,M7 Intelli IT AFib,-

Empty values are written as a single space or ``-``. Rows are newest first.

The ``TruRead`` column marks the device's triple-measurement mode: three rows marked
``TruRead`` (individual measurements) are followed by one row marked ``Average``
holding the series average. The OMRON connect report counts only single
measurements and averages; this parser does the same by default.
"""

from __future__ import annotations

import csv
import dataclasses
import glob
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from omron_bp_report.errors import AppError, Issue
from omron_bp_report.models import MeasurementKind, Reading

TRUREAD_MODES = ("average", "individual")
"""``average``: a TruRead series counts as one reading (as in the OMRON app).
``individual``: every individual measurement counts and the averages are dropped."""

TRUREAD_WINDOW = timedelta(minutes=10)
"""Maximum time between an individual TruRead measurement and its series average."""

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("Date",),
    "time": ("Time",),
    "systolic": ("Systolic (mmHg)", "Systolic"),
    "diastolic": ("Diastolic (mmHg)", "Diastolic"),
    "pulse": ("Pulse (bpm)", "Pulse"),
    "symptoms": ("Symptoms",),
    "consumed": ("Consumed",),
    "truread": ("TruRead",),
    "irregular_heartbeat": ("Irregular heartbeat detected", "Irregular Heartbeat"),
    "body_movement": ("Body Movement",),
    "cuff_wrap": ("Cuff wrap guide",),
    "positioning": ("Positioning Indicator",),
    "measurement_mode": ("Measurement Mode",),
    "possible_afib": ("Possible AFib",),
    "device": ("Device",),
    "notes": ("Notes",),
}
"""Known header names for each field. Add aliases here to support other export variants."""

REQUIRED_FIELDS = ("date", "time", "systolic", "diastolic")

_EMPTY = {"", "-", "--", "—", "–"}
_NEGATIVE = {"no", "none", "false", "0", "off", "not detected"}
_MONTHS = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_KIND_ORDER = {MeasurementKind.TRUREAD: 0, MeasurementKind.SINGLE: 1, MeasurementKind.AVERAGE: 2}


def _normalize_header(header: str) -> str:
    return " ".join(header.strip().lower().split())


_ALIAS_LOOKUP = {
    _normalize_header(alias): field_name
    for field_name, aliases in HEADER_ALIASES.items()
    for alias in aliases
}


@dataclass(slots=True)
class ParseResult:
    """Readings loaded from one or more CSV files."""

    readings: list[Reading]
    row_count: int
    devices: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


# --------------------------------------------------------------------------- values


def clean(value: str | None) -> str | None:
    """Strip a cell value; OMRON's placeholders for "no value" become None."""
    if value is None:
        return None
    value = value.strip()
    return None if value in _EMPTY else value


def parse_date(text: str) -> date:
    """Parse ``16 Jan 2026`` (also ``Jan 16, 2026`` and ISO ``2026-01-16``).

    Month names are matched on their first three English letters, so the result
    does not depend on the operating system locale.
    """
    parts = text.replace(",", " ").replace(".", " ").split()
    if len(parts) == 3:
        if parts[1][:3].lower() in _MONTHS:
            return date(int(parts[2]), _MONTHS[parts[1][:3].lower()], int(parts[0]))
        if parts[0][:3].lower() in _MONTHS:
            return date(int(parts[2]), _MONTHS[parts[0][:3].lower()], int(parts[1]))
    return date.fromisoformat(text.strip())


def parse_time(text: str) -> time:
    """Parse ``16:10``, ``16:10:00`` or ``4:10 PM``."""
    value = text.strip().upper()
    suffix = None
    if value.endswith(("AM", "PM")):
        suffix, value = value[-2:], value[:-2].strip()
    parts = [int(p) for p in value.split(":")]
    if len(parts) not in (2, 3):
        raise ValueError(f"invalid time: {text!r}")
    hour, minute = parts[0], parts[1]
    second = parts[2] if len(parts) == 3 else 0
    if suffix:
        if not 1 <= hour <= 12:
            raise ValueError(f"invalid time: {text!r}")
        hour = hour % 12 + (12 if suffix == "PM" else 0)
    return time(hour, minute, second)


def parse_int(text: str) -> int:
    return int(float(text.strip().replace(",", ".")))


def parse_kind(value: str | None) -> MeasurementKind | None:
    """Map the ``TruRead`` column to a kind; None for an unknown value."""
    value = clean(value)
    if value is None:
        return MeasurementKind.SINGLE
    lowered = value.lower()
    if lowered == "truread":
        return MeasurementKind.TRUREAD
    if lowered == "average":
        return MeasurementKind.AVERAGE
    return None


def parse_flag(value: str | None) -> bool:
    """True when a detection column holds a value such as ``Detected``."""
    value = clean(value)
    return value is not None and value.lower() not in _NEGATIVE


# --------------------------------------------------------------------------- files


def expand_inputs(inputs: Iterable[str | Path]) -> list[Path]:
    """Resolve CLI inputs: files, directories (all ``*.csv`` inside) and glob patterns."""
    paths: list[Path] = []
    for item in inputs:
        text = str(item)
        path = Path(text)
        if path.is_dir():
            paths.extend(sorted(path.glob("*.csv")))
        elif glob.has_magic(text):
            matches = sorted(Path(p) for p in glob.glob(text))
            if not matches:
                raise AppError("no_files_match", pattern=text)
            paths.extend(matches)
        else:
            paths.append(path)
    unique = list(dict.fromkeys(p.resolve() for p in paths))
    if not unique:
        raise AppError("no_input_files")
    return unique


def read_csv(path: Path) -> tuple[list[Reading], list[Issue]]:
    """Read every measurement row of one OMRON CSV export (no TruRead grouping)."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except FileNotFoundError:
        raise AppError("file_not_found", path=str(path)) from None
    except UnicodeDecodeError:
        raise AppError("file_encoding", path=str(path)) from None
    except OSError as exc:
        raise AppError("file_unreadable", path=str(path), reason=str(exc)) from None

    header_index = next((i for i, row in enumerate(rows) if any(c.strip() for c in row)), None)
    if header_index is None:
        raise AppError("file_empty", path=str(path))

    columns: dict[str, int] = {}
    for index, name in enumerate(rows[header_index]):
        field_name = _ALIAS_LOOKUP.get(_normalize_header(name))
        if field_name and field_name not in columns:
            columns[field_name] = index
    missing = [HEADER_ALIASES[f][0] for f in REQUIRED_FIELDS if f not in columns]
    if missing:
        raise AppError("missing_columns", path=str(path), columns=", ".join(missing))

    readings: list[Reading] = []
    issues: list[Issue] = []
    for line, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        if not any(cell.strip() for cell in row):
            continue

        def get(name: str, row: list[str] = row) -> str | None:
            index = columns.get(name)
            return row[index] if index is not None and index < len(row) else None

        try:
            timestamp = datetime.combine(
                parse_date(get("date") or ""), parse_time(get("time") or "")
            )
            systolic = parse_int(get("systolic") or "")
            diastolic = parse_int(get("diastolic") or "")
            pulse_text = clean(get("pulse"))
            pulse = parse_int(pulse_text) if pulse_text else None
        except ValueError:
            issues.append(Issue("row_skipped", {"file": path.name, "line": line}))
            continue

        kind = parse_kind(get("truread"))
        if kind is None:
            issues.append(
                Issue("unknown_truread", {"file": path.name, "line": line, "value": get("truread")})
            )
            kind = MeasurementKind.SINGLE

        readings.append(
            Reading(
                timestamp=timestamp,
                systolic=systolic,
                diastolic=diastolic,
                pulse=pulse,
                kind=kind,
                possible_afib=parse_flag(get("possible_afib")),
                irregular_heartbeat=parse_flag(get("irregular_heartbeat")),
                body_movement=parse_flag(get("body_movement")),
                cuff_wrap=clean(get("cuff_wrap")),
                positioning=clean(get("positioning")),
                measurement_mode=clean(get("measurement_mode")),
                symptoms=clean(get("symptoms")),
                consumed=clean(get("consumed")),
                notes=clean(get("notes")),
                device=clean(get("device")),
                source=path.name,
                line=line,
            )
        )
    return readings, issues


# --------------------------------------------------------------------------- processing


def _sort_key(reading: Reading) -> tuple:
    return (reading.timestamp, _KIND_ORDER[reading.kind])


def merge_rows(row_lists: Iterable[Sequence[Reading]]) -> tuple[list[Reading], list[Issue]]:
    """Merge rows from several files, drop exact duplicates, sort oldest first."""
    seen: set[tuple] = set()
    merged: list[Reading] = []
    duplicates = 0
    for rows in row_lists:
        for row in rows:
            if row.dedup_key in seen:
                duplicates += 1
                continue
            seen.add(row.dedup_key)
            merged.append(row)
    merged.sort(key=_sort_key)
    issues = [Issue("duplicates_removed", {"count": duplicates})] if duplicates else []
    return merged, issues


def build_readings(
    rows: Sequence[Reading], mode: str = "average"
) -> tuple[list[Reading], list[Issue]]:
    """Turn CSV rows into the readings used for the report.

    ``average`` mode: each ``Average`` row becomes one reading and the ``TruRead``
    rows taken up to :data:`TRUREAD_WINDOW` before it are attached as its
    ``components``. A ``TruRead`` row without an average (an interrupted series)
    is kept as a reading of its own and reported as an issue.

    ``individual`` mode: every single and individual TruRead measurement is a
    reading; the device averages are dropped so nothing is counted twice.
    """
    if mode not in TRUREAD_MODES:
        raise AppError("invalid_truread_mode", value=mode)
    ordered = sorted(rows, key=_sort_key)
    if mode == "individual":
        return [r for r in ordered if r.kind is not MeasurementKind.AVERAGE], []

    readings: list[Reading] = []
    issues: list[Issue] = []
    pending: list[Reading] = []

    def keep_orphans(orphans: Iterable[Reading]) -> None:
        for orphan in orphans:
            issues.append(
                Issue("truread_orphan", {"timestamp": orphan.timestamp.strftime("%Y-%m-%d %H:%M")})
            )
            readings.append(orphan)

    for row in ordered:
        if row.kind is MeasurementKind.TRUREAD:
            pending.append(row)
            continue
        recent = [p for p in pending if row.timestamp - p.timestamp <= TRUREAD_WINDOW]
        stale = [p for p in pending if row.timestamp - p.timestamp > TRUREAD_WINDOW]
        keep_orphans(stale)
        if row.kind is MeasurementKind.AVERAGE:
            readings.append(dataclasses.replace(row, components=recent))
            pending = []
        else:
            readings.append(row)
            pending = recent
    keep_orphans(pending)
    readings.sort(key=_sort_key)
    return readings, issues


def filter_by_date(
    readings: Iterable[Reading], start: date | None = None, end: date | None = None
) -> list[Reading]:
    """Keep readings whose date lies within ``start``..``end`` (both inclusive)."""
    return [
        r for r in readings if (start is None or r.day >= start) and (end is None or r.day <= end)
    ]


def load_readings(paths: Sequence[Path], mode: str = "average") -> ParseResult:
    """Read, merge and group one or more OMRON CSV exports."""
    issues: list[Issue] = []
    row_lists = []
    for path in paths:
        rows, file_issues = read_csv(path)
        row_lists.append(rows)
        issues.extend(file_issues)
    rows, merge_issues = merge_rows(row_lists)
    issues.extend(merge_issues)
    readings, build_issues = build_readings(rows, mode)
    issues.extend(build_issues)
    devices = list(dict.fromkeys(r.device for r in rows if r.device))
    return ParseResult(readings=readings, row_count=len(rows), devices=devices, issues=issues)
