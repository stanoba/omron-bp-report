from __future__ import annotations

from pathlib import Path

import pytest

from omron_bp_report.cli import main

EXAMPLE = Path(__file__).parents[1] / "config.example.toml"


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
