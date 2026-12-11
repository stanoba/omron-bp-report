from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

HEADER = (
    "Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm),Symptoms,Consumed,TruRead,"
    "Irregular heartbeat detected,Body Movement,Cuff wrap guide,Positioning Indicator,"
    "Measurement Mode,Possible AFib,Device,Notes"
)


def omron_row(
    day: str,
    time: str,
    sys_: int,
    dia: int,
    pulse: int,
    truread: str = "-",
    afib: bool = False,
    ihb: bool = False,
    notes: str = "-",
) -> str:
    """One CSV row in the exact layout of an OMRON connect export."""
    return ",".join(
        [
            day,
            time,
            str(sys_),
            str(dia),
            str(pulse),
            "-",
            "-",
            truread,
            "Detected" if ihb else " ",
            " ",
            " ",
            " ",
            " ",
            "Detected" if afib else " ",
            "M7 Intelli IT AFib",
            notes,
        ]
    )


@pytest.fixture
def write_csv(tmp_path: Path) -> Callable[..., Path]:
    """Write OMRON-format rows (newest first, trailing blank lines) to a temp file."""

    def _write(rows: list[str], name: str = "export.csv", header: str = HEADER) -> Path:
        path = tmp_path / name
        path.write_text(header + "\n" + "\n".join(rows) + "\n\n\n", encoding="utf-8")
        return path

    return _write


@pytest.fixture
def sample_csv() -> Path:
    """Synthetic two-week export (28 readings, 10 of them TruRead series)."""
    return FIXTURES / "omron_sample.csv"


# A small synthetic export: three single readings and three TruRead series, AFib
# detected on the last three readings. In "average" mode this gives 6 readings:
# 136/86 (avg), 135/82, 147/92, 127/70 (avg), 116/71 (avg), 122/68.
# 16 Jan 2026 is a Friday.
SMALL_ROWS = [
    omron_row("16 Jan 2026", "17:40", 122, 68, 64, afib=True),
    omron_row("16 Jan 2026", "17:35", 116, 71, 69, "Average", afib=True),
    omron_row("16 Jan 2026", "17:35", 114, 72, 70, "TruRead", afib=True),
    omron_row("16 Jan 2026", "17:33", 115, 70, 68, "TruRead", afib=True),
    omron_row("16 Jan 2026", "17:31", 119, 71, 69, "TruRead", afib=True),
    omron_row("16 Jan 2026", "17:28", 127, 70, 73, "Average", afib=True),
    omron_row("16 Jan 2026", "17:28", 129, 71, 75, "TruRead", afib=True),
    omron_row("16 Jan 2026", "17:26", 125, 68, 71, "TruRead", afib=True),
    omron_row("16 Jan 2026", "17:24", 127, 71, 73, "TruRead", afib=True),
    omron_row("16 Jan 2026", "15:42", 147, 92, 79),
    omron_row("16 Jan 2026", "12:48", 135, 82, 66, notes="Before lunch"),
    omron_row("16 Jan 2026", "12:45", 136, 86, 72, "Average"),
    omron_row("16 Jan 2026", "12:45", 131, 87, 72, "TruRead"),
    omron_row("16 Jan 2026", "12:43", 138, 85, 73, "TruRead"),
    omron_row("16 Jan 2026", "12:41", 139, 86, 71, "TruRead"),
]
