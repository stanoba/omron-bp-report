# omron-bp-report

![Example report: the summary page, the overview with the trend chart and events, and a page of detailed readings](docs/report-preview.png)

<sub>Example made from the synthetic test data: the brief version (left and middle) and a page
of detailed readings from the full report (right).</sub>

Turn CSV exports from the **OMRON connect** app into a clear, printable **PDF blood pressure
report**, in **English or Slovak**.

The tool was built for the OMRON M7 Intelli IT AFib (readings synced over Bluetooth to
OMRON connect and exported as CSV). It should also work with other OMRON monitors whose
export has the same columns. Only blood pressure and pulse are reported.

> **Not a medical device, not an OMRON product.** The report is for information only and
> does not replace a physician. This project is not affiliated with OMRON. See the
> [Disclaimer](#disclaimer).

## What the report contains

The full report has four parts:

1. **Summary**: patient details, average BP and its category, average pulse, number of
   readings, possible AFib detections, the share of readings at or above the home threshold,
   the share within the personal target range, a statistics table (mean, SD, min, max, also
   for pulse pressure and mean arterial pressure) and the classification table with counts.
2. **Charts**: every reading over time with daily means, the home threshold and the personal
   target band (pulse in a separate panel), the numbered [events](#events) from the config,
   and the number of readings per category.
3. **Analysis**: min/mean/max by time of day (night, morning, afternoon, evening) and by
   day of the week, and a table of daily averages. If the daily averages would leave only a
   few rows on the next page, the two charts of this page get lower so that it all fits.
4. **Detailed readings**: every reading with its date and time, category, detections (AFib,
   irregular heartbeat, body movement), TruRead marks and notes, and the events as
   highlighted rows.

In the detailed readings and the daily averages, a line in the category colour starts each
row; in the detailed readings a thin line also separates the days.

**Values outside the usual range are in bold**, so it is clear which value of a row is out
of range: blood pressure from the first category above normal (with ESH 2023 the systolic
value from 130 or the diastolic from 85 mmHg, high normal; see
[Classification](#classification-and-targets)) or below 90/60 mmHg, and a pulse outside
60–100/min. This applies to the readings, the daily averages, the statistics (mean, min and
max) and the means by time of day and day of the week; a note in the report says so. The
limits for low pressure and pulse are in `[thresholds]`.

A **brief version** (`--brief`) has exactly two A4 pages, for a physician who needs the
averages rather than every reading: the summary page, and a page with the trend chart,
the time-of-day table and the readings per category. Its file name ends in `_brief`, so it
does not replace the full report.

Both are [templates](#templates), lists of report modules: you can change them or add your
own in `config.toml`. [`config.example.toml`](config.example.toml) has three for a
physician: `internist` for the treatment of high blood pressure and arrhythmia,
`cardiologist` for the heart, and `gp` for the general practitioner (see
[Templates for physicians](#templates-for-physicians)).

## Requirements

- Python 3.11 or newer
- `matplotlib`, `fpdf2` and `cryptography` (installed automatically)

## Installation

```powershell
git clone https://github.com/stanoba/omron-bp-report.git
cd omron-bp-report
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

On Linux/macOS activate the environment with `source .venv/bin/activate`.

If PowerShell refuses to run `Activate.ps1` (script execution is disabled), skip the
activation and call the tool directly as `.venv\Scripts\omron-bp-report.exe`.

## Getting the data

1. Sync the monitor with the OMRON connect app over Bluetooth.
2. In OMRON connect, export your readings as **CSV**. The file is named like
   `Your Requested OMRON Report from 1 Jan 2026 to 31 Jan 2026.csv`. The exact menu
   depends on the app version.
3. Copy the CSV file(s) into the `data/` folder of this repository. The folder is part
   of the repository, but everything you put in it is git-ignored.

## Usage

```powershell
copy config.example.toml config.toml   # then edit config.toml
omron-bp-report data                    # all CSV files in data/
```

The PDF is written to `reports/bp_report_<from>_<to>_<language>.pdf` (the contents of
`reports/` are git-ignored too) and a short summary is printed. For the synthetic sample in
this repository (`omron-bp-report tests\fixtures\omron_sample.csv`):

```
Blood pressure report 2 Mar 2026 – 15 Mar 2026
Readings: 28 (days: 14, files: 1)
Average: 131/84 mmHg, pulse 70 bpm – High normal
Possible AFib detected: 2
At or above the home threshold 135/85: 61%
PDF saved: reports\bp_report_2026-03-02_2026-03-15_en.pdf
```

More examples:

```powershell
# Slovak report
omron-bp-report data\export.csv --lang sk

# Brief two-page report for the physician
omron-bp-report data --brief

# A template from config.toml (see Templates): for the cardiologist, or your own
omron-bp-report data -t cardiologist
omron-bp-report data -t doctor --days 30

# Several exports (overlapping rows are removed), a whole folder or a glob pattern
omron-bp-report data\
omron-bp-report "data\*.csv" --from 2026-11-01 --to 2026-11-30

# Only the last 30 days (counted back from the day of the last reading)
omron-bp-report data --days 30

# Another classification scheme, another output file
omron-bp-report data\export.csv --scheme esc2024 -o reports\november.pdf
```

`python -m omron_bp_report` works the same as `omron-bp-report`.

| Option | Meaning |
|---|---|
| `INPUT ...` | CSV file(s), folder(s) or glob pattern(s) |
| `-c, --config PATH` | config file (default `./config.toml`; without one, defaults are used) |
| `-l, --lang en\|sk` | report language (overrides `report.language`) |
| `--from YYYY-MM-DD`, `--to YYYY-MM-DD` | limit the report period |
| `--days N` | only the last N days, up to `--to` or else up to the day of the last reading (not with `--from`) |
| `-s, --scheme esh2023\|esc2024\|aha2017\|custom` | classification scheme |
| `--truread average\|individual` | how TruRead series are counted (see below) |
| `-t, --template NAME` | report template: `full`, `brief` or one from the config (overrides `report.template`) |
| `--brief` | same as `--template brief` |
| `-o, --output PATH` | output PDF file, or folder for the generated file name |
| `-v, --verbose` | show a traceback on errors |

## Configuration

`config.toml` holds personal data and is **git-ignored**. Start from
[`config.example.toml`](config.example.toml); every setting is optional.

| Key | Default | Meaning |
|---|---|---|
| `patient.name` | – | name shown in the report |
| `patient.birth_date` | – | `YYYY-MM-DD`; used for the age and the age-based target |
| `patient.sex` | – | `male`, `female` or `other` (shown only) |
| `[[medication]]` | – | the patient's medicines, shown on the patient card: `name`, `dose` (how much at a time when not one tablet, or a note; free text), `times` (when taken every day) and `blood_pressure = true` for a blood pressure medicine, see [Medicines](#medicines) |
| `report.language` | `en` | `en` or `sk` |
| `report.output_dir` | `reports` | output folder |
| `report.classification` | `esh2023` | `esh2023`, `esc2024`, `aha2017` or `custom` |
| `report.truread` | `average` | `average` or `individual` |
| `report.show_truread_individual` | `false` | list the individual TruRead measurements in the details |
| `report.template` | `full` | `full`, `brief` (two pages) or a `[template.NAME]`; `report.layout` is its older name |
| `report.before_after_days` | `7` | how many days before and after each event the `before_after` module compares |
| `report.sections.*` | `true` | `summary`, `charts`, `analysis`, `details` on or off (full template only) |
| `report.encrypt` | `false` | `true`: the PDF opens only with `report.password`, see [Password](#password) |
| `report.password` | – | the password of all reports |
| `thresholds.home_systolic` / `home_diastolic` | `135` / `85` | home hypertension threshold |
| `thresholds.low_systolic` / `low_diastolic` | `90` / `60` | values below them are in bold in the tables and count as low in `low_pressure` |
| `thresholds.pulse_min` / `pulse_max` | `60` / `100` | a pulse outside this range is in bold in the tables |
| `targets.mode` | `auto` | `auto` (by age) or `custom` |
| `targets.systolic_min` … `diastolic_max` | – | override the target limits |
| `time_of_day.periods` | 4 periods | list of `{ key, start, end, label }` |
| `[[custom_scheme]]` | – | categories of the custom scheme |
| `[[event]]` | – | events with `date`, optional `time` and `description`, see [Events](#events) |
| `[template.NAME]` | – | report templates with `modules`, `compact` and `subtitle`, see [Templates](#templates) |

Unknown keys produce a warning; invalid values stop the program with a message that names
the key.

### Events

Note anything that may affect blood pressure, such as a medication change or an illness, as
an `[[event]]` in `config.toml`:

```toml
[[event]]
date = 2026-01-12
time = "08:00"           # optional
description = "Ramipril 5 mg changed to 10 mg"

[[event]]
date = 2026-01-20
description = "Flu with fever for three days"
```

Events within the report period are numbered by date and time and marked with a dotted line
in the trend chart: at their time, or at the start of their day when they have no time. In
a report with the detailed readings (the full report) they are also highlighted rows of that
table, with the same numbers: an event with a time goes between the readings around it
(before a reading at the same minute), one without a time before the first reading of its
day, so the readings around a change are easy to see. Without the detailed readings, as in
the brief version, they are listed under the trend chart instead. Events outside the period
are left out, so one config can keep the whole history. A single-day report draws lines only
for events with a time. In the brief version a long list of events makes the trend chart
lower and, if needed, leaves out the category chart (page 1 has the same numbers), so the
report stays at two pages. About a dozen events with one-line descriptions fit; a longer
list continues on a third page.

The `before_after` [module](#templates) (in the `internist` and `gp`
[templates](#templates-for-physicians)) compares the means of the readings up to 7 days
(`report.before_after_days`) before each event with those up to 7 days from it on. A window
ends earlier at another event or at the edge of the report period, so each comparison shows
one event; the dates and the number of readings are in the table.

### Medicines

```toml
[[medication]]
name = "Ramipril 5 mg"
times = ["08:00"]
blood_pressure = true

[[medication]]
name = "Metoprolol 50 mg"
dose = "1/2"                # how much at a time when it is not one tablet, or a note
times = ["08:00", "20:00"]
blood_pressure = true

[[medication]]
name = "Atorvastatin 20 mg"
times = ["20:00"]
```

The patient card on page 1 lists the medicines by the time they are taken, in one
paragraph: "**08:00** Ramipril 5 mg, Metoprolol 50 mg (1/2) · **20:00** Metoprolol
50 mg (1/2), Atorvastatin 20 mg"; medicines without `times` come last. Page 1 gets
tighter spacing if it needs it to hold them. They are the current medicines; enter the
changes as [events](#events). `blood_pressure = true` marks a blood pressure medicine:
only those count for the time after the medicine in `low_pressure`.

The `low_pressure` module (in the `internist` template) is for a treatment that lowers the
pressure too much, for example a low diastolic pressure in the hours after the medicine. It
groups the readings by the time after the blood pressure medicines (their `times`): up to
3 hours before a dose, and 0–2, 2–4, 4–8 and 8 or more hours after it, each period between
two events on its own. For each group it gives the mean (min–max) and
how many readings are low, below `low_systolic` or `low_diastolic` in `[thresholds]`, and
then lists the low readings with the time after the medicine (−0:38 is 38 minutes before a
dose). With several doses a day, for example at 09:00, 15:00 and 18:00, a reading belongs
to the dose before it, or to the next one when that is up to 3 hours away (less when the
doses are closer together); the rows then name the dose, as in "0–2 h after the 15:00
dose", and the list gives "15:00 +0:26". Without blood pressure medicines with times the
module groups the readings by the time-of-day periods.

### Templates

A template lists the modules of a report in order. `new_page` starts a new page; the
modules up to the next `new_page` follow each other, and what does not fit continues on the
next page. Page 1 always starts with the title and the period.

| Module | Contents |
|---|---|
| `patient` | patient details and the tiles with the main numbers |
| `statistics` | mean, SD, min and max of the pressures, the pulse, pulse pressure and MAP |
| `variability` | how much the pressure varies: SD and coefficient of variation, SD of the daily means (from 3 days), morning and evening means and their difference, pulse pressure and the readings with 60 mmHg or more |
| `classification` | the categories of the scheme with their limits and the number of readings |
| `notes` | what the categories, the home threshold, the target and the bold values mean, and the disclaimer |
| `trend` | the trend chart; the events are listed under it when the template has no `details` |
| `categories` | the chart of readings per category |
| `before_after` | for each event, the means of the readings before and after it and their change (left out without events) |
| `low_pressure` | the readings by the time after the medicine (or by time of day) between the events: mean (min–max) and how many are low, and a list of the low readings |
| `time_of_day` | mean (min–max) by time of day |
| `day_charts` | charts by time of day and by day of the week, side by side |
| `weekdays` | mean (min–max) by day of the week |
| `daily` | daily averages with their category |
| `pulse` | readings by pulse (below the usual range, up to 80/min, above 80/min, above the range): how many, on how many days and their mean pressure, and a list of the readings outside the range (left out when the monitor gave no pulse) |
| `arrhythmia` | readings with a possible AFib or an irregular heartbeat: how many, on how many days, their mean pressure and pulse, and a list of them |
| `details` | every reading, with the events as highlighted rows |

```toml
[template.doctor]
subtitle = { en = "For the physician", sk = "Pre lekára" }
modules = [
  "patient", "statistics", "notes", "new_page",
  "trend", "time_of_day", "new_page",
  "daily", "details",
]
```

`omron-bp-report data -t doctor` then writes `bp_report_<from>_<to>_en_doctor.pdf`, and
`template = "doctor"` in `[report]` makes it the default.

- **`full` and `brief`** are built in; their modules are in
  [`config.example.toml`](config.example.toml). A `[template.full]` or `[template.brief]`
  table changes them, and the keys it leaves out keep their built-in values.
- **`compact = true`** saves space, as in the brief version: the trend chart is lower, and
  when a page does not fit, the category chart is left out (if the template has the
  classification, which has the same numbers) and the trend chart may get lower still.
- **`subtitle`** is shown after the period on page 1: a text, or
  `{ en = "...", sk = "..." }`.
- When the modules of a page run only a little over it, their charts (`trend`,
  `day_charts`) get lower so that the page holds them all; without such charts, or when
  that is not enough, the spacing gets tighter.
- Time-of-day and weekday modules next to each other share one heading.
- `notes` explains the bold values. On a page without it, the first module with bold values
  has the explanation under its heading (a compact template gives it only once).
- `[report.sections]` is an older way to switch parts of the full template off.

#### Templates for physicians

[`config.example.toml`](config.example.toml) has three templates for physicians. They are
not built in: copy them into your `config.toml` and change or remove them as you like. Each
starts with the summary page (`patient`, `statistics`, `classification`, `notes`) and has
the physician as the subtitle after the period. The events are listed under the trend
chart, as these templates have no detailed readings.

| Template | For | Pages after the summary |
|---|---|---|
| `internist` | the treatment of high blood pressure and arrhythmia: did a change of medicine work, when in the day is the pressure high or too low, the pulse and the AFib detections | `trend`, `before_after` · `time_of_day`, `day_charts`, `daily` · `low_pressure` · `pulse`, `arrhythmia` |
| `cardiologist` | the heart: how much the pressure varies (and the morning and evening means), the pulse pressure, the pulse and the rhythm | `trend`, `variability` · `pulse`, `arrhythmia` |
| `gp` | the general practitioner, for example with the treatment of high cholesterol: an overview and how changes (another medicine, an illness) went with the blood pressure; two pages | `trend`, `before_after`, `time_of_day` |

Enter the changes in treatment as [events](#events) so that `before_after` can compare the
readings around them; without events it is left out.

### Password

```toml
[report]
encrypt = true
password = "…"
```

With `encrypt = true` the PDF opens only with `report.password` (AES-256, which current
PDF readers support). The patient's name and the other metadata are encrypted too;
printing and copying are not limited. `encrypt = false` turns the protection off and keeps
the password in the config.

One password protects all reports, so the physician needs it: give it another way than
the PDF, because a password in the same email protects nothing. A password the physician
already knows, such as the patient's national ID number, keeps out someone who gets the
report by mistake; but anyone who knows the number, or tries enough of them, can open it.

## Classification and targets

Each reading is classified with the selected scheme. A reading falls into the **highest
category reached by its systolic or diastolic value** (the "and/or" rule of the guidelines).

**ESH 2023** (`esh2023`, default; the same categories as ESC/ESH 2018 and the OMRON app):

| Category | Systolic | | Diastolic |
|---|---|---|---|
| Optimal | <120 | and | <80 |
| Normal | 120–129 | and/or | 80–84 |
| High normal | 130–139 | and/or | 85–89 |
| Grade 1 hypertension | 140–159 | and/or | 90–99 |
| Grade 2 hypertension | 160–179 | and/or | 100–109 |
| Grade 3 hypertension | ≥180 | and/or | ≥110 |
| Isolated systolic hypertension | ≥140 | and | <90 |

Isolated systolic hypertension is counted as its own category, as in the OMRON report.

**ESC 2024** (`esc2024`): Non-elevated <120 and <70 · Elevated 120–139 and/or 70–89 ·
Hypertension ≥140 and/or ≥90.

**ACC/AHA 2017** (`aha2017`): Normal <120 and <80 · Elevated 120–129 and <80 · Stage 1
130–139 or 80–89 · Stage 2 ≥140 or ≥90 · Hypertensive crisis >180 and/or >120.

**Custom** (`custom`): your own categories in `[[custom_scheme]]`, see the example config.

**Above normal.** Values in bold start at the first category above normal pressure: high
normal with ESH 2023 (130/85), elevated with ESC 2024 (120/70) and ACC/AHA 2017 (120
systolic; 80 diastolic, stage 1), and the second category of a custom scheme.

**Home threshold.** Home readings are usually lower than office readings. ESH defines
hypertension in home measurements as **≥135/85 mmHg**. The report shows the share of
readings at or above this threshold (configurable).

**Personal target by age.** Guidelines do not change the BP categories with age, but they
do change the treatment targets. With `targets.mode = "auto"` the target range comes from
the 2023 ESH Guidelines for the patient's age:

| Age | Systolic | Diastolic |
|---|---|---|
| 18–64 | 120–129 | 70–79 |
| 65–79 | 130–139 | 70–79 |
| 80+ | 140–150 | 70–79 |

These are office targets, applied to home readings as an approximation. Any limit can be
changed in `[targets]`, for example to the values your physician recommends.

References:

- Mancia G. et al. *2023 ESH Guidelines for the management of arterial hypertension.*
  Journal of Hypertension, 2023.
- McEvoy J. W. et al. *2024 ESC Guidelines for the management of elevated blood pressure
  and hypertension.* European Heart Journal, 2024.
- Whelton P. K. et al. *2017 ACC/AHA Guideline for the Prevention, Detection, Evaluation,
  and Management of High Blood Pressure in Adults.* Hypertension, 2018.

## TruRead

In TruRead mode the monitor takes three measurements in a row. The export contains the
three individual rows (`TruRead`) and one row with their average (`Average`).

- `truread = "average"` (default): a series counts as **one reading**, the device's
  average, like in the OMRON connect report. The individual measurements can be listed
  under it in the details (`show_truread_individual = true`).
- `truread = "individual"`: every measurement counts and the averages are dropped, so
  nothing is counted twice.

All averages are rounded half-up (66.5 → 67), like in the OMRON app.

## Development

```powershell
pip install -e ".[dev]"
pytest
ruff check src tests
ruff format src tests
```

Test data in `tests/fixtures/` is synthetic. Do not commit real health data: `*.csv`
(except the fixtures), `*.pdf`, `config.toml` and the contents of `data/` and `reports/`
are git-ignored. The two folders are kept in the repository by an empty `.gitkeep` file.

Translations live in `src/omron_bp_report/locales/*.toml`. A test checks that every
language has the same keys and placeholders. To add a language, copy `en.toml`,
translate it and add its code to `LANGUAGES` in `i18n.py`.

If the console shows `?` instead of accented characters when you redirect the output, set
`PYTHONUTF8=1`.

## Disclaimer

**Not medical advice.** This software is not a medical device and is not certified for
clinical use. The report is generated automatically from home measurements and is for
information only. It is not a diagnosis and does not replace a consultation with a
physician. Never start, stop or change any treatment based on this report alone. If you
have symptoms or very high readings, contact a physician or emergency services.

**No guarantee of correctness.** The categories, thresholds and target ranges are taken
from published guidelines (see [Classification and targets](#classification-and-targets))
and may be simplified, outdated or unsuitable for a particular patient. The age-based
targets are office values applied to home readings as an approximation. The "possible
AFib" and other detections are copied from the monitor's export as they are; this tool
does not evaluate them. Always check the values against the original data.

**Not affiliated with OMRON.** This is an independent open source project. It is not
affiliated with, endorsed, sponsored or supported by OMRON Healthcare Co., Ltd. or any
of its subsidiaries. OMRON, OMRON connect, TruRead and Intelli IT are trademarks of
their respective owners and are used here only to describe compatibility. The CSV format
is not documented publicly and may change with any app update.

**Privacy.** The tool runs locally and sends no data anywhere. Exports, the config file
and the generated PDFs contain health data and personal details: store and share them
with care. They are git-ignored, so they are not committed by accident.

**No warranty.** The software is provided "as is", without warranty of any kind, as
stated in the [MIT License](LICENSE). The authors are not liable for any damage arising
from its use.

## Third-party software

The tool uses these libraries, installed from PyPI; none of them is included in this
repository:

| Package | License |
|---|---|
| [matplotlib](https://matplotlib.org/) | Matplotlib License (PSF-based, BSD-compatible) |
| [fpdf2](https://github.com/py-pdf/fpdf2) | LGPL-3.0 |
| [cryptography](https://cryptography.io/) (encrypts a report with a password) | Apache-2.0 or BSD-3-Clause |
| numpy, pillow, fonttools and other matplotlib dependencies | BSD, MIT and similar permissive licenses |

The generated PDFs embed a subset of the **DejaVu Sans** font that ships with matplotlib
(free license, embedding allowed). fpdf2 is used as an unmodified library. If you
distribute a bundled build (for example a single `.exe`), include the fpdf2 license and
let users replace that library, as the LGPL requires.

## License

[MIT](LICENSE)
