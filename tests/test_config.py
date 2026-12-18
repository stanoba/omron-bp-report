from __future__ import annotations

import tomllib
from datetime import date, datetime, time
from pathlib import Path

import pytest

from omron_bp_report.config import load_config, parse_config
from omron_bp_report.errors import AppError
from omron_bp_report.i18n import Translator
from omron_bp_report.models import Event, Limits, events_between
from omron_bp_report.report.templates import BRIEF, BUILTIN_TEMPLATES, FULL, NEW_PAGE

EXAMPLE = Path(__file__).parents[1] / "config.example.toml"


def test_defaults():
    config, issues = parse_config({})
    assert issues == []
    assert config.report.language == "en"
    assert config.report.classification == "esh2023"
    assert config.report.truread == "average"
    assert config.report.template == "full"
    assert config.template() == FULL
    assert config.templates == BUILTIN_TEMPLATES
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


def test_example_medications_parse_when_uncommented():
    text = EXAMPLE.read_text(encoding="utf-8")
    block = text[text.index("# [[medication]]") : text.index("[report]")]
    data = tomllib.loads("\n".join(line.removeprefix("# ") for line in block.splitlines()))
    config, issues = parse_config(data)
    assert issues == []
    names = [m.name for m in config.patient.medications]
    assert names == ["Ramipril 5 mg", "Metoprolol 50 mg", "Atorvastatin 20 mg"]
    assert config.patient.medication_times == (time(8), time(20))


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


def test_templates():
    config, issues = parse_config(
        {
            "report": {"template": "doctor"},
            "template": {
                "doctor": {
                    "modules": ["patient", "trend", NEW_PAGE, "daily"],
                    "subtitle": {"en": "For the GP", "sk": "Pre lekára"},
                },
                "short-2": {"modules": ["trend"], "compact": True, "subtitle": "Kontrola"},
            },
        }
    )
    assert issues == []
    doctor = config.template()
    assert doctor.key == "doctor"
    assert doctor.pages == (("patient", "trend"), ("daily",))
    assert not doctor.compact
    assert doctor.subtitle == {"en": "For the GP", "sk": "Pre lekára"}
    short = config.template("short-2")
    assert short.compact
    assert short.subtitle == {"en": "Kontrola", "sk": "Kontrola"}
    assert config.template("brief") == BRIEF


def test_builtin_templates_can_be_changed():
    config, _ = parse_config(
        {
            "template": {
                "full": {"modules": ["patient", "details"]},
                "brief": {"modules": ["patient", NEW_PAGE, "trend"], "subtitle": ""},
            }
        }
    )
    full, brief = config.template("full"), config.template("brief")
    assert full.modules == ("patient", "details")
    assert not full.compact
    # The keys left out keep the built-in values; an empty subtitle hides it.
    assert brief.compact
    assert brief.subtitle == {"en": "", "sk": ""}
    config, _ = parse_config({"template": {"brief": {"compact": False}}})
    assert config.template("brief").modules == BRIEF.modules
    assert config.template("brief").subtitle_key == BRIEF.subtitle_key


def test_sections_apply_to_the_full_template_only():
    config, _ = parse_config({"report": {"sections": {"charts": False, "details": False}}})
    assert "trend" not in config.template("full").modules
    assert "details" not in config.template().modules
    assert config.template("brief") == BRIEF


def test_layout_is_the_older_name_of_template():
    config, issues = parse_config({"report": {"layout": "brief"}})
    assert issues == []
    assert config.report.template == "brief"
    config, issues = parse_config({"report": {"layout": "brief", "template": "full"}})
    assert issues == []
    assert config.report.template == "full"
    with pytest.raises(AppError) as exc:  # only full and brief, as before templates
        parse_config({"report": {"layout": "gp"}})
    assert exc.value.code == "config_invalid_value"


def test_unknown_template():
    config, _ = parse_config({})
    with pytest.raises(AppError) as exc:
        config.template("doctor")
    assert exc.value.code == "unknown_template"
    assert exc.value.params["allowed"] == "full, brief"


def _template(**keys) -> dict:
    """A config with the template x."""
    return {"template": {"x": keys}}


MODULES_KEY = "template.x.modules"


@pytest.mark.parametrize(
    ("data", "code", "key"),
    [
        ({"report": {"template": "doctor"}}, "config_invalid_value", "report.template"),
        (_template(), "config_missing_key", MODULES_KEY),
        (_template(modules="trend"), INVALID, MODULES_KEY),
        (_template(modules=[]), INVALID, MODULES_KEY),
        (_template(modules=[NEW_PAGE]), INVALID, MODULES_KEY),
        (_template(modules=["trend", 1]), INVALID, MODULES_KEY),
        (_template(modules=["trends"]), "config_invalid_value", MODULES_KEY),
        (_template(modules=["trend"], compact="yes"), INVALID, "template.x.compact"),
        (_template(modules=["trend"], subtitle=1), INVALID, "template.x.subtitle"),
        (
            {"template": {"my report": {"modules": ["trend"]}}},
            "config_invalid_name",
            "template.my report",
        ),
        ({"template": {"x": "trend"}}, INVALID, "template.x"),
        ({"template": "brief"}, INVALID, "template"),
    ],
)
def test_invalid_templates(data, code, key):
    with pytest.raises(AppError) as exc:
        parse_config(data)
    assert exc.value.code == code
    assert exc.value.params["key"] == key


def test_template_unknown_key_warns():
    _, issues = parse_config({"template": {"x": {"modules": ["trend"], "colour": "red"}}})
    assert [i.params["key"] for i in issues] == ["template.x.colour"]


def test_example_templates():
    text = EXAMPLE.read_text(encoding="utf-8")
    block = text[text.index("# [template.full]") : text.index("# Templates for physicians")]
    uncommented = "\n".join(line.removeprefix("#").removeprefix(" ") for line in block.splitlines())
    config, issues = parse_config(tomllib.loads(text.replace(block, uncommented + "\n")))
    assert issues == []
    # The commented full and brief are the built-in ones.
    assert config.template("full").modules == FULL.modules
    brief = config.template("brief")
    assert (brief.modules, brief.compact) == (BRIEF.modules, BRIEF.compact)
    assert brief.subtitle["sk"] == "Skrátená verzia"
    # The templates for physicians are in the example only, not built in.
    assert set(BUILTIN_TEMPLATES) == {"full", "brief"}
    config, issues = parse_config(tomllib.loads(text))
    assert issues == []
    assert list(config.templates) == ["full", "brief", "internist", "cardiologist", "gp"]
    assert config.template("gp").pages[-1] == ("trend", "before_after", "time_of_day")
    assert config.template("internist").subtitle_text(Translator("sk")) == "Pre internistu"


def test_password():
    config, _ = parse_config({})
    report = config.report
    assert (report.encrypt, report.password, report.pdf_password) == (False, None, None)
    config, issues = parse_config({"report": {"encrypt": True, "password": "5005141234"}})
    assert issues == []
    assert config.report.pdf_password == "5005141234"
    assert "5005141234" not in repr(config)
    # encrypt = false: the password stays in the config, the PDF has none.
    config, _ = parse_config({"report": {"encrypt": False, "password": "5005141234"}})
    assert config.report.pdf_password is None


@pytest.mark.parametrize("password", [None, ""])
def test_encrypt_needs_a_password(password):
    report = {"encrypt": True} | ({} if password is None else {"password": password})
    with pytest.raises(AppError) as exc:
        parse_config({"report": report})
    assert exc.value.code == "config_missing_key"
    assert exc.value.params == {"key": "report.password"}


def test_password_is_a_string():
    with pytest.raises(AppError) as exc:
        parse_config({"report": {"encrypt": True, "password": 5005141234}})
    assert exc.value.code == INVALID
    assert exc.value.params == {"key": "report.password", "expected": "string"}


def test_before_after_days():
    config, _ = parse_config({})
    assert config.report.before_after_days == 7
    config, _ = parse_config({"report": {"before_after_days": 14}})
    assert config.report.before_after_days == 14
    for value, code in ((0, "config_invalid_value"), ("7", INVALID)):
        with pytest.raises(AppError) as exc:
            parse_config({"report": {"before_after_days": value}})
        assert exc.value.code == code
        assert exc.value.params["key"] == "report.before_after_days"


def test_medications():
    config, _ = parse_config({})
    assert config.patient.medications == ()
    assert config.patient.medication_times == ()
    data = {
        "medication": [
            {
                "name": " Ramipril 5 mg ",
                "dose": "1 tablet",
                "times": ["9:00"],
                "blood_pressure": True,
            },
            {"name": "Atorvastatin 20 mg", "times": ["20:00"]},
            {"name": "Metoprolol", "times": ["21:00", time(9)], "blood_pressure": True},
            {"name": "Ibuprofen", "dose": "when needed"},
        ]
    }
    config, issues = parse_config(data)
    assert issues == []
    ramipril, statin, metoprolol, ibuprofen = config.patient.medications
    assert (ramipril.name, ramipril.dose, ramipril.times) == (
        "Ramipril 5 mg",
        "1 tablet",
        (time(9),),
    )
    assert not statin.blood_pressure and statin.dose is None
    assert metoprolol.times == (time(9), time(21))
    assert ibuprofen.times == ()
    # Only the blood pressure medicines count for the time after the medicine.
    assert config.patient.medication_times == (time(9), time(21))


@pytest.mark.parametrize(
    ("item", "code", "params"),
    [
        ({"dose": "1 tablet"}, "config_missing_key", {"key": "medication[0].name"}),
        ({"name": " "}, "config_missing_key", {"key": "medication[0].name"}),
        (
            {"name": "A", "times": "09:00"},
            INVALID,
            {"key": "medication[0].times", "expected": "list_of_times"},
        ),
        (
            {"name": "A", "times": ["09:00", "25:00"]},
            INVALID,
            {"key": "medication[0].times[1]", "expected": "time"},
        ),
        (
            {"name": "A", "blood_pressure": "yes"},
            INVALID,
            {"key": "medication[0].blood_pressure", "expected": "boolean"},
        ),
    ],
)
def test_invalid_medications(item, code, params):
    with pytest.raises(AppError) as exc:
        parse_config({"medication": [item]})
    assert exc.value.code == code
    assert exc.value.params == params


def test_medication_unknown_key_warns():
    _, issues = parse_config({"medication": [{"name": "A", "time": "09:00"}]})
    assert [(i.code, i.params["key"]) for i in issues] == [
        ("config_unknown_key", "medication[0].time")
    ]
