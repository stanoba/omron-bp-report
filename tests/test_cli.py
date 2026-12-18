from __future__ import annotations

import re
from pathlib import Path

import pytest

from omron_bp_report.cli import main

EXAMPLE = Path(__file__).parents[1] / "config.example.toml"


def page_count(pdf: Path) -> int:
    return len(re.findall(rb"/Type /Page\b(?!s)", pdf.read_bytes()))


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    """Never pick up a developer's real config.toml from the repository root."""
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize("language", ["en", "sk"])
def test_generates_pdf(sample_csv, tmp_path, capsys, language):
    code = main([str(sample_csv), "-c", str(EXAMPLE), "--lang", language, "-o", str(tmp_path)])
    assert code == 0
    pdf = tmp_path / f"bp_report_2026-03-02_2026-03-15_{language}.pdf"
    assert pdf.read_bytes().startswith(b"%PDF")
    assert b"/Type /Page" in pdf.read_bytes()
    out = capsys.readouterr().out
    assert "28" in out
    assert str(pdf) in out


def test_output_file_name_and_options(sample_csv, tmp_path):
    target = tmp_path / "custom.pdf"
    code = main(
        [
            str(sample_csv),
            "-o",
            str(target),
            "--scheme",
            "aha2017",
            "--truread",
            "individual",
            "--from",
            "2026-03-05",
            "--to",
            "2026-03-08",
        ]
    )
    assert code == 0
    assert target.is_file()


@pytest.mark.parametrize(
    ("options", "name"),
    [
        (["--days", "3"], "bp_report_2026-03-13_2026-03-15_en.pdf"),
        (["--days", "1"], "bp_report_2026-03-15_2026-03-15_en.pdf"),
        (["--days", "7", "--to", "2026-03-10"], "bp_report_2026-03-04_2026-03-10_en.pdf"),
        (["--days", "100"], "bp_report_2025-12-06_2026-03-15_en.pdf"),
    ],
)
def test_last_days(sample_csv, tmp_path, options, name):
    """The sample has readings from 2 to 15 March 2026; --days counts back from the last one."""
    assert main([str(sample_csv), "-o", str(tmp_path), *options]) == 0
    assert [path.name for path in tmp_path.glob("*.pdf")] == [name]


def test_last_days_without_readings(sample_csv, capsys):
    assert main([str(sample_csv), "--days", "3", "--to", "2026-02-27"]) == 1
    assert "no readings" in capsys.readouterr().err


@pytest.mark.parametrize(
    "options", [["--days", "0"], ["--days", "x"], ["--days", "3", "--from", "2026-03-05"]]
)
def test_last_days_invalid(sample_csv, options):
    with pytest.raises(SystemExit) as exit_info:
        main([str(sample_csv), *options])
    assert exit_info.value.code == 2


def test_single_day_and_all_sections_off(write_csv, tmp_path):
    from tests.conftest import SMALL_ROWS

    config = tmp_path / "config.toml"
    config.write_text(
        "[report.sections]\nsummary = false\ncharts = true\nanalysis = false\ndetails = false\n",
        encoding="utf-8",
    )
    code = main([str(write_csv(SMALL_ROWS)), "-o", str(tmp_path / "one_day.pdf")])
    assert code == 0
    assert (tmp_path / "one_day.pdf").is_file()


def test_missing_input_file(tmp_path, capsys):
    assert main([str(tmp_path / "nope.csv")]) == 1
    assert "file not found" in capsys.readouterr().err


def test_no_readings_in_period(sample_csv, capsys):
    assert main([str(sample_csv), "--from", "2030-01-01"]) == 1
    assert "no readings" in capsys.readouterr().err


def test_errors_are_translated(sample_csv, capsys):
    assert main([str(sample_csv), "--lang", "sk", "--from", "2030-01-01"]) == 1
    assert "nie sú žiadne merania" in capsys.readouterr().err


def test_invalid_config(sample_csv, tmp_path, capsys):
    config = tmp_path / "bad.toml"
    config.write_text('[thresholds]\nhome_systolic = "high"\n', encoding="utf-8")
    assert main([str(sample_csv), "-c", str(config)]) == 1
    assert "thresholds.home_systolic" in capsys.readouterr().err


@pytest.mark.parametrize("language", ["en", "sk"])
def test_brief_report_has_two_pages(sample_csv, tmp_path, language):
    code = main([str(sample_csv), "-c", str(EXAMPLE), "--lang", language, "--brief", "-o", "."])
    assert code == 0
    brief = tmp_path / f"bp_report_2026-03-02_2026-03-15_{language}_brief.pdf"
    assert page_count(brief) == 2


def test_brief_report_single_day(write_csv, tmp_path):
    from tests.conftest import SMALL_ROWS

    code = main([str(write_csv(SMALL_ROWS)), "--layout", "brief", "-o", str(tmp_path / "b.pdf")])
    assert code == 0
    assert page_count(tmp_path / "b.pdf") == 2


def test_layout_from_config_and_cli_override(sample_csv, tmp_path):
    (tmp_path / "config.toml").write_text('[report]\nlayout = "brief"\n', encoding="utf-8")
    assert main([str(sample_csv), "-o", "."]) == 0
    assert (tmp_path / "bp_report_2026-03-02_2026-03-15_en_brief.pdf").is_file()
    assert main([str(sample_csv), "--layout", "full", "-o", "."]) == 0
    full = tmp_path / "bp_report_2026-03-02_2026-03-15_en.pdf"
    assert page_count(full) > 2


def _events_config(path: Path, days: list[str], layout: str = "full", long: bool = True) -> Path:
    blocks = [f'[report]\nlayout = "{layout}"\n']
    for day in days:
        text = (
            f"Event on {day}: a medication change with a description long enough to wrap "
            "onto a second line in the list of events in the PDF report"
            if long
            else f"Medication change on {day}"
        )
        blocks.append(f'[[event]]\ndate = {day}\ndescription = "{text}"\n')
    path.write_text("\n".join(blocks), encoding="utf-8")
    return path


@pytest.mark.parametrize(("count", "long"), [(2, True), (6, True), (12, False)])
def test_brief_report_with_events_keeps_two_pages(sample_csv, tmp_path, count, long):
    days = [f"2026-03-{day:02d}" for day in range(2, 2 + count)]
    config = _events_config(tmp_path / "events.toml", days, layout="brief", long=long)
    assert main([str(sample_csv), "-c", str(config), "-o", "brief.pdf"]) == 0
    assert page_count(tmp_path / "brief.pdf") == 2


def test_full_report_with_events(sample_csv, tmp_path):
    days = ["2026-03-01", "2026-03-02", "2026-03-09", "2026-03-09", "2026-03-20"]
    config = _events_config(tmp_path / "events.toml", days)
    assert main([str(sample_csv), "-c", str(config), "--lang", "sk", "-o", "full.pdf"]) == 0
    assert (tmp_path / "full.pdf").is_file()


@pytest.mark.parametrize("layout", ["full", "brief"])
def test_reports_with_event_times(sample_csv, write_csv, tmp_path, layout):
    from tests.conftest import SMALL_ROWS

    config = tmp_path / "events.toml"
    config.write_text(
        f'[report]\nlayout = "{layout}"\n'
        '[[event]]\ndate = 2026-03-05\ntime = "14:30"\ndescription = "Ramipril changed"\n'
        '[[event]]\ndate = 2026-03-05\ntime = "15:00"\ndescription = "Close to the one before"\n'
        '[[event]]\ndate = 2026-03-15\ntime = "23:59"\ndescription = "Last minute"\n'
        '[[event]]\ndate = 2026-01-16\ntime = "17:30"\ndescription = "Between readings"\n'
        '[[event]]\ndate = 2026-01-16\ndescription = "Start of the single day"\n',
        encoding="utf-8",
    )
    assert main([str(sample_csv), "-c", str(config), "-o", "several_days.pdf"]) == 0
    assert (tmp_path / "several_days.pdf").is_file()
    single_day = write_csv(SMALL_ROWS)
    assert main([str(single_day), "-c", str(config), "-o", "single_day.pdf"]) == 0
    assert (tmp_path / "single_day.pdf").is_file()


def test_full_report_without_details_lists_the_events(sample_csv, tmp_path):
    """The events are rows of the detailed readings; without them, a list under the chart."""
    config = _events_config(tmp_path / "events.toml", ["2026-03-02", "2026-03-09"])
    with config.open("a", encoding="utf-8") as file:
        file.write("\n[report.sections]\ndetails = false\n")
    assert main([str(sample_csv), "-c", str(config), "-o", "no_details.pdf"]) == 0
    assert (tmp_path / "no_details.pdf").is_file()


def test_single_day_report_with_event(write_csv, tmp_path):
    from tests.conftest import SMALL_ROWS

    config = _events_config(tmp_path / "events.toml", ["2026-01-16"], layout="brief")
    assert main([str(write_csv(SMALL_ROWS)), "-c", str(config), "-o", "day.pdf"]) == 0
    assert page_count(tmp_path / "day.pdf") == 2


def test_template_from_the_config(sample_csv, tmp_path):
    (tmp_path / "config.toml").write_text(
        '[template.doctor]\nmodules = ["patient", "statistics", "new_page", "trend"]\n'
        'subtitle = "For the GP"\n',
        encoding="utf-8",
    )
    assert main([str(sample_csv), "-t", "doctor", "-o", "."]) == 0
    doctor = tmp_path / "bp_report_2026-03-02_2026-03-15_en_doctor.pdf"
    assert page_count(doctor) == 2
    assert main([str(sample_csv), "--template", "brief", "-o", "."]) == 0
    assert page_count(tmp_path / "bp_report_2026-03-02_2026-03-15_en_brief.pdf") == 2
    # A template for a physician from the example config; no events, so no before_after.
    assert main([str(sample_csv), "-c", str(EXAMPLE), "-t", "gp", "-o", "."]) == 0
    assert page_count(tmp_path / "bp_report_2026-03-02_2026-03-15_en_gp.pdf") == 2


def test_unknown_template(sample_csv, capsys):
    assert main([str(sample_csv), "--lang", "sk", "-t", "doctor"]) == 1
    assert "neznáma šablóna 'doctor' (dostupné: full, brief)" in capsys.readouterr().err


def test_password(sample_csv, tmp_path, capsys):
    """encrypt = true: the PDF opens only with the password, its metadata is encrypted."""
    config = tmp_path / "config.toml"
    settings = '[patient]\nname = "John Doe"\n\n[report]\npassword = "secret 123"\n'
    config.write_text(settings + "encrypt = true\n", encoding="utf-8")
    assert main([str(sample_csv), "-o", str(tmp_path / "a.pdf")]) == 0
    data = (tmp_path / "a.pdf").read_bytes()
    assert b"/Encrypt" in data and b"/AESV3" in data
    assert b"John Doe" not in data
    assert page_count(tmp_path / "a.pdf") == 5
    assert "report.password" in capsys.readouterr().out

    config.write_text(settings + "encrypt = false\n", encoding="utf-8")
    assert main([str(sample_csv), "-o", str(tmp_path / "b.pdf")]) == 0
    data = (tmp_path / "b.pdf").read_bytes()
    assert b"/Encrypt" not in data and b"John Doe" in data
    assert "report.password" not in capsys.readouterr().out
