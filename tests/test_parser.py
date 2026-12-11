from __future__ import annotations

from datetime import date, datetime, time

import pytest

from omron_bp_report.errors import AppError
from omron_bp_report.models import MeasurementKind
from omron_bp_report.parser import (
    build_readings,
    clean,
    expand_inputs,
    filter_by_date,
    load_readings,
    parse_date,
    parse_flag,
    parse_time,
    read_csv,
)
from tests.conftest import SMALL_ROWS, omron_row


def test_clean_treats_omron_placeholders_as_empty():
    assert clean(" ") is None
    assert clean("-") is None
    assert clean("") is None
    assert clean(None) is None
    assert clean(" Detected ") == "Detected"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("16 Jan 2026", date(2026, 1, 16)),
        ("1 Sep 2026", date(2026, 9, 1)),
        ("Jan 16, 2026", date(2026, 1, 16)),
        ("2026-01-16", date(2026, 1, 16)),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("16:10", time(16, 10)),
        ("07:05:30", time(7, 5, 30)),
        ("4:10 PM", time(16, 10)),
        ("12:05 AM", time(0, 5)),
        ("12:05 PM", time(12, 5)),
    ],
)
def test_parse_time(text, expected):
    assert parse_time(text) == expected


def test_parse_flag():
    assert parse_flag("Detected") is True
    assert parse_flag(" ") is False
    assert parse_flag("Not detected") is False


def test_read_csv_reads_all_rows(write_csv):
    rows, issues = read_csv(write_csv(SMALL_ROWS))
    assert issues == []
    assert len(rows) == 15
    first = rows[0]
    assert first.timestamp == datetime(2026, 1, 16, 17, 40)
    assert (first.systolic, first.diastolic, first.pulse) == (122, 68, 64)
    assert first.kind is MeasurementKind.SINGLE
    assert first.possible_afib is True
    assert first.irregular_heartbeat is False
    assert first.device == "M7 Intelli IT AFib"
    assert first.notes is None
    assert rows[10].notes == "Before lunch"
    kinds = [r.kind for r in rows]
    assert kinds.count(MeasurementKind.AVERAGE) == 3
    assert kinds.count(MeasurementKind.TRUREAD) == 9


def test_average_mode_groups_truread_series(write_csv):
    rows, _ = read_csv(write_csv(SMALL_ROWS))
    readings, issues = build_readings(rows, "average")
    assert issues == []
    assert [r.timestamp.strftime("%H:%M") for r in readings] == [
        "12:45", "12:48", "15:42", "17:28", "17:35", "17:40",
    ]  # fmt: skip
    averages = [r for r in readings if r.kind is MeasurementKind.AVERAGE]
    assert len(averages) == 3
    assert all(len(r.components) == 3 for r in averages)
    assert [c.systolic for c in averages[0].components] == [139, 138, 131]
    assert sum(r.possible_afib for r in readings) == 3


def test_individual_mode_drops_device_averages(write_csv):
    rows, _ = read_csv(write_csv(SMALL_ROWS))
    readings, _ = build_readings(rows, "individual")
    assert len(readings) == 12
    assert all(r.kind is not MeasurementKind.AVERAGE for r in readings)


def test_orphan_truread_rows_are_kept_with_issue(write_csv):
    path = write_csv(
        [
            omron_row("17 Jan 2026", "08:00", 120, 80, 70),
            omron_row("16 Jan 2026", "20:02", 130, 85, 70, "TruRead"),
            omron_row("16 Jan 2026", "20:00", 132, 84, 70, "TruRead"),
        ]
    )
    result = load_readings([path])
    assert len(result.readings) == 3
    assert [i.code for i in result.issues] == ["truread_orphan", "truread_orphan"]


def test_merge_removes_duplicates_from_overlapping_exports(write_csv):
    a = write_csv(SMALL_ROWS[:9], name="a.csv")
    b = write_csv(SMALL_ROWS[5:], name="b.csv")
    result = load_readings([a, b])
    assert result.row_count == 15
    assert len(result.readings) == 6
    assert [i.code for i in result.issues] == ["duplicates_removed"]
    assert result.issues[0].params == {"count": 4}
    assert result.devices == ["M7 Intelli IT AFib"]


def test_bad_row_is_skipped(write_csv):
    path = write_csv([omron_row("16 Jan 2026", "17:40", 122, 68, 64), "16 Jan 2026,xx,,,,"])
    result = load_readings([path])
    assert len(result.readings) == 1
    assert result.issues[0].code == "row_skipped"
    assert result.issues[0].params["line"] == 3


def test_columns_matched_by_name_not_position(write_csv):
    path = write_csv(
        ["70,80,120,16 Jan 2026,17:40"],
        header="Pulse (bpm),Diastolic (mmHg),Systolic (mmHg),Date,Time",
    )
    reading = load_readings([path]).readings[0]
    assert (reading.systolic, reading.diastolic, reading.pulse) == (120, 80, 70)


def test_missing_required_columns(write_csv):
    path = write_csv(["16 Jan 2026,17:40"], header="Date,Time")
    with pytest.raises(AppError) as exc:
        read_csv(path)
    assert exc.value.code == "missing_columns"
    assert "Systolic (mmHg)" in exc.value.params["columns"]


def test_missing_file(tmp_path):
    with pytest.raises(AppError) as exc:
        read_csv(tmp_path / "nope.csv")
    assert exc.value.code == "file_not_found"


def test_filter_by_date(sample_csv):
    readings = load_readings([sample_csv]).readings
    subset = filter_by_date(readings, date(2026, 3, 5), date(2026, 3, 6))
    assert {r.day for r in subset} == {date(2026, 3, 5), date(2026, 3, 6)}


def test_sample_fixture_counts(sample_csv):
    result = load_readings([sample_csv])
    assert result.row_count == 58
    assert len(result.readings) == 28
    assert len(load_readings([sample_csv], "individual").readings) == 48


def test_expand_inputs_directory_and_glob(sample_csv):
    assert expand_inputs([sample_csv.parent]) == [sample_csv.resolve()]
    assert expand_inputs([str(sample_csv.parent / "omron_*.csv")]) == [sample_csv.resolve()]
    with pytest.raises(AppError):
        expand_inputs([str(sample_csv.parent / "nothing_*.csv")])
