from __future__ import annotations

import tomllib
from datetime import date, datetime, time
from pathlib import Path

import pytest

from omron_bp_report.config import load_config, parse_config
from omron_bp_report.errors import AppError
from omron_bp_report.models import Event, Limits, events_between

EXAMPLE = Path(__file__).parents[1] / "config.example.toml"


def test_defaults():
    config, issues = parse_config({})
    assert issues == []
    assert config.report.language == "en"
    assert config.report.classification == "esh2023"
    assert config.report.truread == "average"
    assert config.report.layout == "full"
    assert (config.home_systolic, config.home_diastolic) == (135, 85)
    assert config.targets.mode == "auto"
    assert [p.key for p in config.periods] == ["night", "morning", "afternoon", "evening"]
    assert config.patient.name is None


def test_example_config_is_valid():
    config, issues = load_config(EXAMPLE)
    assert issues == []
    assert config.patient.name == "John Doe"
    assert config.patient.birth_date == date(1950, 5, 14)
    assert config.patient.sex == "male"
    assert all(config.report.sections.values())
    assert config.periods[3].end == 24 * 60


def test_example_custom_scheme_parses_when_uncommented():
    text = EXAMPLE.read_text(encoding="utf-8")
    custom = text[text.index("# [[custom_scheme]]") :]
    uncommented = "\n".join(line.removeprefix("# ") for line in custom.splitlines())
    data = tomllib.loads(uncommented)
    data["report"] = {"classification": "custom"}
    config, issues = parse_config(data)
    assert issues == []
    assert [c.key for c in config.custom_categories] == ["ok", "elevated", "high"]
    assert config.custom_categories[1].labels["sk"] == "Zvýšený"


def test_birth_date_as_string():
    config, _ = parse_config({"patient": {"birth_date": "1946-12-11"}})
    assert config.patient.birth_date == date(1946, 12, 11)


def test_unknown_keys_are_reported():
    _, issues = parse_config({"patient": {"nmae": "x"}, "colors": {}})
    assert sorted(i.params["key"] for i in issues) == ["colors", "patient.nmae"]


INVALID = "config_invalid_type"


@pytest.mark.parametrize(
    ("data", "code", "key"),
    [
        ({"report": {"language": "de"}}, "config_invalid_value", "report.language"),
        ({"report": {"classification": "who"}}, "config_invalid_value", "report.classification"),
        ({"report": {"layout": "short"}}, "config_invalid_value", "report.layout"),
        ({"patient": {"sex": "m"}}, "config_invalid_value", "patient.sex"),
        ({"thresholds": {"home_systolic": "135"}}, INVALID, "thresholds.home_systolic"),
        ({"thresholds": {"home_systolic": True}}, INVALID, "thresholds.home_systolic"),
        ({"patient": {"birth_date": "14.5.1950"}}, "config_invalid_type", "patient.birth_date"),
        ({"report": {"sections": {"charts": "no"}}}, INVALID, "report.sections.charts"),
        (
            {"time_of_day": {"periods": [{"key": "x", "start": "25:00", "end": "06:00"}]}},
            "config_invalid_type",
            "time_of_day.periods[0].start",
        ),
    ],
)
def test_invalid_values(data, code, key):
    with pytest.raises(AppError) as exc:
        parse_config(data)
    assert exc.value.code == code
    assert exc.value.params["key"] == key


def test_custom_classification_requires_scheme():
    with pytest.raises(AppError) as exc:
        parse_config({"report": {"classification": "custom"}})
    assert exc.value.code == "custom_scheme_missing"


def test_custom_periods_with_labels():
    config, _ = parse_config(
        {
            "time_of_day": {
                "periods": [
                    {"key": "day", "start": "06:00", "end": "22:00"},
                    {"key": "sleep", "start": "22:00", "end": "06:00", "label": {"en": "Sleep"}},
                ]
            }
        }
    )
    assert [p.span for p in config.periods] == ["06:00–22:00", "22:00–06:00"]
    assert config.periods[1].labels == {"en": "Sleep"}


def test_load_config_errors(tmp_path):
    with pytest.raises(AppError) as exc:
        load_config(tmp_path / "missing.toml")
    assert exc.value.code == "config_not_found"
    broken = tmp_path / "broken.toml"
    broken.write_text("[patient\nname = 1", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        load_config(broken)
    assert exc.value.code == "config_syntax"


def test_no_config_file_uses_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config, issues = load_config(None)
    assert config.path is None
    assert [i.code for i in issues] == ["config_not_found_defaults"]


def test_events_are_parsed_and_sorted():
    config, issues = parse_config(
        {
            "event": [
                {"date": date(2026, 1, 20), "description": " Flu "},
                {"date": "2026-01-12", "description": "Ramipril 10 mg"},
                {"date": datetime(2026, 1, 15, 8, 0), "description": "Stress at work"},
            ]
        }
    )
    assert issues == []
    assert config.events == (
        Event(date(2026, 1, 12), "Ramipril 10 mg"),
        Event(date(2026, 1, 15), "Stress at work", time(8, 0)),
        Event(date(2026, 1, 20), "Flu"),
    )


def test_event_times():
    day = date(2026, 1, 15)
    config, issues = parse_config(
        {
            "event": [
                {"date": day, "time": "14:30", "description": "afternoon"},
                {"date": day, "time": time(7, 5, 40), "description": "TOML time"},
                {"date": datetime(2026, 1, 15, 9, 15, 30), "description": "TOML date-time"},
                {"date": datetime(2026, 1, 15, 9, 0), "time": "21:00", "description": "both"},
                {"date": day, "time": "00:00", "description": "midnight"},
                {"date": day, "description": "no time"},
            ]
        }
    )
    assert issues == []
    assert [(e.time, e.description) for e in config.events] == [
        (None, "no time"),  # the start of the day, before an event at 00:00
        (time(0, 0), "midnight"),
        (time(7, 5), "TOML time"),
        (time(9, 15), "TOML date-time"),
        (time(14, 30), "afternoon"),
        (time(21, 0), "both"),  # an explicit time wins over the time of a date-time
    ]
    assert config.events[0].moment == datetime(2026, 1, 15, 0, 0)
    assert config.events[-1].moment == datetime(2026, 1, 15, 21, 0)


@pytest.mark.parametrize("value", ["25:00", "24:00", "8.30", "", 830])
def test_invalid_event_time(value):
    with pytest.raises(AppError) as exc:
        parse_config({"event": [{"date": date(2026, 1, 20), "time": value, "description": "x"}]})
    assert exc.value.code == INVALID
    assert exc.value.params["key"] == "event[0].time"


@pytest.mark.parametrize(
    ("event", "code", "key"),
    [
        ({"description": "Flu"}, "config_missing_key", "event[0].date"),
        ({"date": date(2026, 1, 20)}, "config_missing_key", "event[0].description"),
        (
            {"date": date(2026, 1, 20), "description": "  "},
            "config_missing_key",
            "event[0].description",
        ),
        ({"date": "20.1.2026", "description": "Flu"}, INVALID, "event[0].date"),
        ({"date": date(2026, 1, 20), "description": 5}, INVALID, "event[0].description"),
    ],
)
def test_invalid_events(event, code, key):
    with pytest.raises(AppError) as exc:
        parse_config({"event": [event]})
    assert exc.value.code == code
    assert exc.value.params["key"] == key


def test_event_unknown_key_warns():
    _, issues = parse_config({"event": [{"date": date(2026, 1, 20), "description": "x", "end": 1}]})
    assert [i.params["key"] for i in issues] == ["event[0].end"]


def test_example_events_parse_when_uncommented():
    text = EXAMPLE.read_text(encoding="utf-8")
    block = text[text.index("# [[event]]") : text.index("# Custom classification scheme")]
    data = tomllib.loads("\n".join(line.removeprefix("# ") for line in block.splitlines()))
    config, issues = parse_config(data)
    assert issues == []
    assert [(e.day, e.time) for e in config.events] == [
        (date(2026, 1, 12), time(8, 0)),
        (date(2026, 1, 20), None),
    ]


def test_events_between():
    events = [Event(date(2026, 3, d), f"day {d}") for d in (20, 1, 2, 15, 16)]
    selected = events_between(events, date(2026, 3, 2), date(2026, 3, 15))
    assert [e.day.day for e in selected] == [2, 15]


def test_limits_default_and_custom():
    config, _ = parse_config({})
    assert config.limits == Limits(low_systolic=90, low_diastolic=60, pulse_min=60, pulse_max=100)
    config, issues = parse_config({"thresholds": {"pulse_min": 50, "low_systolic": 100}})
    assert issues == []
    assert config.limits == Limits(low_systolic=100, low_diastolic=60, pulse_min=50, pulse_max=100)


@pytest.mark.parametrize(
    ("thresholds", "code", "key"),
    [
        ({"pulse_min": 100, "pulse_max": 100}, "config_not_lower", "thresholds.pulse_min"),
        ({"pulse_max": 55}, "config_not_lower", "thresholds.pulse_min"),
        ({"low_diastolic": "60"}, INVALID, "thresholds.low_diastolic"),
    ],
)
def test_invalid_limits(thresholds, code, key):
    with pytest.raises(AppError) as exc:
        parse_config({"thresholds": thresholds})
    assert exc.value.code == code
    assert exc.value.params["key"] == key
