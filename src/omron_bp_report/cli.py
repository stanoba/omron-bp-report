"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from omron_bp_report import __version__
from omron_bp_report.analysis import analyze
from omron_bp_report.classification import SCHEME_KEYS, get_scheme
from omron_bp_report.config import LAYOUTS, Config, load_config
from omron_bp_report.errors import AppError, Issue
from omron_bp_report.i18n import LANGUAGES, Translator
from omron_bp_report.models import events_between
from omron_bp_report.parser import TRUREAD_MODES, expand_inputs, filter_by_date, load_readings
from omron_bp_report.report.pdf import ReportContext, output_filename, render_pdf
from omron_bp_report.targets import resolve_target


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date {text!r}, expected YYYY-MM-DD") from None


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"invalid number of days {text!r}, expected 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omron-bp-report",
        description="Create a PDF blood pressure report from OMRON connect CSV exports.",
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="INPUT",
        help="CSV export(s) from OMRON connect; files, directories or glob patterns",
    )
    parser.add_argument("-c", "--config", type=Path, help="config file (default: ./config.toml)")
    parser.add_argument("-l", "--lang", choices=LANGUAGES, help="report language")
    first_day = parser.add_mutually_exclusive_group()
    first_day.add_argument(
        "--from",
        dest="date_from",
        type=_iso_date,
        metavar="YYYY-MM-DD",
        help="first day to include",
    )
    first_day.add_argument(
        "--days",
        type=_positive_int,
        metavar="N",
        help="only the last N days: up to --to, or else up to the day of the last reading",
    )
    parser.add_argument(
        "--to", dest="date_to", type=_iso_date, metavar="YYYY-MM-DD", help="last day to include"
    )
    parser.add_argument("-s", "--scheme", choices=SCHEME_KEYS, help="classification scheme")
    parser.add_argument(
        "--truread",
        choices=TRUREAD_MODES,
        help="count TruRead series as one average or as individual readings",
    )
    parser.add_argument(
        "-t",
        "--template",
        metavar="NAME",
        help="report template: full, brief (two pages) or one from the config",
    )
    parser.add_argument(
        "--brief",
        dest="template",
        action="store_const",
        const="brief",
        help="same as --template brief",
    )
    # The older name of --template, for full and brief.
    parser.add_argument("--layout", dest="template", choices=LAYOUTS, help=argparse.SUPPRESS)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="output PDF file or directory (default: output_dir from config)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show tracebacks on errors")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _print_issues(tr: Translator, issues: Sequence[Issue]) -> None:
    for issue in issues:
        print(
            f"{tr.t('cli.warning')}: {tr.t(f'warning.{issue.code}', **issue.params)}",
            file=sys.stderr,
        )


def _output_path(
    arg: Path | None, config: Config, start: date, end: date, lang: str, template: str
) -> Path:
    name = output_filename(start, end, lang, template)
    if arg is None:
        return config.report.output_dir / name
    if arg.suffix.lower() == ".pdf":
        return arg
    return arg / name


def run(args: argparse.Namespace, state: dict[str, str]) -> int:
    config, config_issues = load_config(args.config)
    language = args.lang or config.report.language
    state["language"] = language
    tr = Translator(language)
    _print_issues(tr, config_issues)

    truread_mode = args.truread or config.report.truread
    template = config.template(args.template)
    paths = expand_inputs(args.inputs)
    result = load_readings(paths, truread_mode)
    _print_issues(tr, result.issues)

    readings = filter_by_date(result.readings, args.date_from, args.date_to)
    date_from = args.date_from
    if args.days is not None and readings:
        # Counted back from the data rather than from today, so an older export works too.
        last_day = args.date_to or readings[-1].day
        date_from = last_day - timedelta(days=args.days - 1)
        readings = filter_by_date(readings, date_from)
    if not readings:
        raise AppError("no_readings")

    scheme = get_scheme(args.scheme or config.report.classification, config.custom_categories)
    start = date_from or readings[0].day
    end = args.date_to or readings[-1].day
    age = config.patient.age_on(end)
    target, target_issues = resolve_target(config.targets.mode, age, config.targets.overrides)
    _print_issues(tr, target_issues)

    analysis = analyze(
        readings, scheme, target, config.home_systolic, config.home_diastolic, config.periods
    )
    context = ReportContext(
        analysis=analysis,
        patient=config.patient,
        age=age,
        devices=result.devices,
        period_start=start,
        period_end=end,
        truread_mode=truread_mode,
        show_truread_individual=config.report.show_truread_individual,
        template=template,
        events=events_between(config.events, start, end),
        before_after_days=config.report.before_after_days,
        limits=config.limits,
    )
    output = _output_path(args.output, config, start, end, language, template.key)
    password = config.report.pdf_password
    path = render_pdf(context, tr, output, password)

    summary = analysis.summary
    print(tr.t("cli.summary_title", start=tr.date(start), end=tr.date(end)))
    print(
        tr.t("cli.summary_readings", count=summary.count, days=summary.day_count, files=len(paths))
    )
    print(
        tr.t(
            "cli.summary_mean",
            systolic=summary.mean_systolic,
            diastolic=summary.mean_diastolic,
            pulse=summary.pulse.mean_rounded if summary.pulse else "—",
            category=tr.category(scheme, summary.mean_category),
        )
    )
    print(tr.t("cli.summary_afib", count=summary.afib))
    print(
        tr.t(
            "cli.summary_above_home",
            percent=tr.percent(analysis.percent(summary.above_home)),
            systolic=analysis.home_systolic,
            diastolic=analysis.home_diastolic,
        )
    )
    print(tr.t("cli.summary_saved", path=str(path)))
    if password:
        print(tr.t("cli.summary_password"))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    state = {"language": args.lang or "en"}
    try:
        return run(args, state)
    except AppError as error:
        if args.verbose:
            raise
        tr = Translator(state["language"])
        params = dict(error.params)
        if "expected" in params:
            params["expected"] = tr.t(f"type.{params['expected']}")
        print(f"{tr.t('cli.error')}: {tr.t(f'error.{error.code}', **params)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
