"""Report charts rendered with matplotlib into PNG bytes.

Colours follow a colour-blind-safe categorical order (validated): systolic =
slot 1 (blue), diastolic = slot 2 (orange), pulse = slot 3 (aqua). Systolic and
diastolic also differ by marker (filled vs. hollow), so colour is never the
only cue. Every chart has a table twin in the PDF.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from datetime import datetime, timedelta

import matplotlib
from matplotlib import dates as mdates
from matplotlib.figure import Figure  # used directly: no pyplot, no GUI backend
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FixedLocator, FuncFormatter, MaxNLocator

from omron_bp_report.analysis import Analysis, GroupStats
from omron_bp_report.i18n import Translator
from omron_bp_report.models import Event

SYSTOLIC = "#257DE0"
DIASTOLIC = "#F47230"
PULSE = "#00B894"
AFIB = "#DC3C3D"
INK = "#191919"
INK_SECONDARY = "#666666"
EVENT = "#191919"
GRID = "#E7E7E7"
AXIS = "#C2C2C2"
SURFACE = "#FFFFFF"

DPI = 200
FULL_WIDTH_IN = 180 / 25.4  # matches the PDF content width (A4 with 15 mm margins)
HALF_WIDTH_IN = FULL_WIDTH_IN / 2 - 0.1  # one of two charts side by side

matplotlib.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 7.5,
        "axes.edgecolor": AXIS,
        "axes.labelcolor": INK_SECONDARY,
        "axes.linewidth": 0.6,
        "xtick.color": INK_SECONDARY,
        "ytick.color": INK_SECONDARY,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "xtick.minor.size": 0,
        "legend.frameon": False,
        "legend.fontsize": 7,
    }
)


def _style_axes(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _to_png(fig: Figure) -> bytes:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=DPI, facecolor=SURFACE)
    return buffer.getvalue()


# --------------------------------------------------------------------------- trend


def trend_chart(
    analysis: Analysis, tr: Translator, height_in: float = 4.4, events: Sequence[Event] = ()
) -> bytes:
    """Every reading (sys filled, dia hollow), daily means, home threshold, target band.

    Pulse is drawn in a separate panel below on the same time axis (never a second y-axis).
    ``events`` are marked with a dotted line at their time, or at the start of their day
    when they have none, numbered from 1 in the given order (the PDF lists them with the
    same numbers). A single-day chart has a time-of-day axis, so it shows only the events
    with a time within its hours.
    """
    readings = analysis.readings
    target = analysis.target
    fig = Figure(figsize=(FULL_WIDTH_IN, height_in), layout="constrained")
    ax, ax_pulse = fig.subplots(2, 1, sharex=True, height_ratios=(3, 1))
    for axis in (ax, ax_pulse):
        _style_axes(axis)

    times = [r.timestamp for r in readings]
    first_day = readings[0].timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
    last_day = readings[-1].timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
    day_count = (last_day - first_day).days + 1

    # Personal target band and home threshold.
    if target.systolic_min is not None or target.systolic_max is not None:
        ax.axhspan(
            target.systolic_min or 0, target.systolic_max or 300, color=SYSTOLIC, alpha=0.08, lw=0
        )
    if target.diastolic_min is not None or target.diastolic_max is not None:
        ax.axhspan(
            target.diastolic_min or 0,
            target.diastolic_max or 300,
            color=DIASTOLIC,
            alpha=0.08,
            lw=0,
        )
    for value in (analysis.home_systolic, analysis.home_diastolic):
        ax.axhline(value, color=INK_SECONDARY, linewidth=0.8, linestyle=(0, (4, 3)))

    # Daily means (drawn at noon of each day).
    if len(analysis.days) > 1:
        noon = [
            datetime.combine(day, datetime.min.time()) + timedelta(hours=12)
            for day, _ in analysis.days
        ]
        ax.plot(noon, [s.systolic.mean for _, s in analysis.days], color=SYSTOLIC, lw=1.4)
        ax.plot(noon, [s.diastolic.mean for _, s in analysis.days], color=DIASTOLIC, lw=1.4)
        pulse_days = [
            (t, s.pulse.mean) for t, (_, s) in zip(noon, analysis.days, strict=True) if s.pulse
        ]
        if len(pulse_days) > 1:
            ax_pulse.plot(*zip(*pulse_days, strict=True), color=PULSE, lw=1.4)

    # Individual readings.
    ax.plot(
        times,
        [r.systolic for r in readings],
        "o",
        ms=4.2,
        color=SYSTOLIC,
        mec=SURFACE,
        mew=0.6,
        zorder=3,
    )
    ax.plot(
        times,
        [r.diastolic for r in readings],
        "o",
        ms=4.0,
        mfc=SURFACE,
        mec=DIASTOLIC,
        mew=1.1,
        zorder=3,
    )
    afib = [r for r in readings if r.possible_afib]
    if afib:
        ax.plot(
            [r.timestamp for r in afib],
            [r.systolic for r in afib],
            "o",
            ms=8.5,
            mfc="none",
            mec=AFIB,
            mew=1.1,
            zorder=4,
        )
    with_pulse = [r for r in readings if r.pulse is not None]
    ax_pulse.plot(
        [r.timestamp for r in with_pulse],
        [r.pulse for r in with_pulse],
        "o",
        ms=3.6,
        color=PULSE,
        mec=SURFACE,
        mew=0.5,
        zorder=3,
    )

    # The x range: a single day gets a time-of-day axis, several days whole days.
    if day_count == 1:
        x_start = readings[0].timestamp.replace(minute=0, second=0) - timedelta(hours=1)
        x_end = readings[-1].timestamp.replace(minute=0, second=0) + timedelta(hours=2)
    else:
        x_start, x_end = first_day, last_day + timedelta(days=1)

    # Events: a dotted line at their time (or the start of their day). Events at the same
    # moment share a line; the labels of lines close together are merged into one.
    numbers_at: dict[datetime, list[int]] = {}
    for number, event in enumerate(events, start=1):
        if x_start <= event.moment <= x_end:
            numbers_at.setdefault(event.moment, []).append(number)
    span = x_end - x_start
    labels: list[tuple[datetime, list[int]]] = []
    for x, numbers in sorted(numbers_at.items()):
        for axis in (ax, ax_pulse):
            axis.axvline(x, color=EVENT, lw=0.9, ls=(0, (1, 1.5)), zorder=2)
        if labels and x - labels[-1][0] < span * 0.04:
            labels[-1][1].extend(numbers)
        else:
            labels.append((x, list(numbers)))
    for x, numbers in labels:
        # Keep the labels at the edges clear of the y-axis labels and inside the chart.
        if x - x_start < span * 0.02:
            align = "left"
        elif x_end - x < span * 0.02:
            align = "right"
        else:
            align = "center"
        ax.text(
            x,
            0.985,
            ",".join(str(n) for n in numbers),
            transform=ax.get_xaxis_transform(),
            ha=align,
            va="top",
            fontsize=6.5,
            fontweight="bold",
            color=INK,
            bbox={"boxstyle": "round,pad=0.25", "fc": SURFACE, "ec": EVENT, "lw": 0.6},
            zorder=5,
        )
    marked_events = bool(numbers_at)

    # Axes.
    low = min(
        [r.diastolic for r in readings]
        + [analysis.home_diastolic]
        + [v for v in (target.diastolic_min,) if v is not None]
    )
    high = max(
        [r.systolic for r in readings]
        + [analysis.home_systolic]
        + [v for v in (target.systolic_max,) if v is not None]
    )
    ax.set_ylim(math.floor((low - 8) / 10) * 10, math.ceil((high + 8) / 10) * 10)
    ax.set_ylabel(tr.t("chart.mmhg"))
    ax_pulse.set_ylabel(tr.t("chart.bpm"))
    ax_pulse.yaxis.set_major_locator(MaxNLocator(3, integer=True))
    if with_pulse:
        pulses = [r.pulse for r in with_pulse]
        ax_pulse.set_ylim(
            math.floor((min(pulses) - 5) / 5) * 5, math.ceil((max(pulses) + 5) / 5) * 5
        )

    if day_count == 1:
        # A single day: a time-of-day axis, the date goes to the axis label.
        hours = max(1, math.ceil(span.total_seconds() / 3600 / 8))
        ax_pulse.set_xlim(x_start, x_end)
        ax_pulse.xaxis.set_major_locator(mdates.HourLocator(interval=hours))
        ax_pulse.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax_pulse.set_xlabel(tr.date(first_day))
        for axis in (ax, ax_pulse):
            axis.grid(axis="x", which="major", color=GRID, linewidth=0.6)
    else:
        # Several days: date labels at noon, a gridline at every midnight.
        ax_pulse.set_xlim(x_start, x_end)
        step = max(1, math.ceil(day_count / 12))
        noon_ticks = [first_day + timedelta(days=i, hours=12) for i in range(0, day_count, step)]
        ax_pulse.xaxis.set_major_locator(FixedLocator(mdates.date2num(noon_ticks)))
        ax_pulse.xaxis.set_major_formatter(
            FuncFormatter(lambda x, _pos: tr.date_short(mdates.num2date(x)))
        )
        midnights = [first_day + timedelta(days=i) for i in range(day_count + 1)]
        for axis in (ax, ax_pulse):
            axis.xaxis.set_minor_locator(FixedLocator(mdates.date2num(midnights)))
            axis.grid(axis="x", which="minor", color=GRID, linewidth=0.6)

    handles = [
        Line2D([], [], marker="o", ls="none", ms=4.2, color=SYSTOLIC, label=tr.t("chart.systolic")),
        Line2D(
            [],
            [],
            marker="o",
            ls="none",
            ms=4.0,
            mfc=SURFACE,
            mec=DIASTOLIC,
            mew=1.1,
            label=tr.t("chart.diastolic"),
        ),
        Line2D([], [], marker="o", ls="none", ms=3.6, color=PULSE, label=tr.t("chart.pulse")),
    ]
    if len(analysis.days) > 1:
        handles.append(Line2D([], [], color=INK_SECONDARY, lw=1.4, label=tr.t("chart.daily_mean")))
    handles.append(
        Line2D(
            [],
            [],
            color=INK_SECONDARY,
            lw=0.8,
            ls=(0, (4, 3)),
            label=tr.t(
                "chart.home_threshold",
                systolic=analysis.home_systolic,
                diastolic=analysis.home_diastolic,
            ),
        )
    )
    handles.append(Patch(color=INK_SECONDARY, alpha=0.15, lw=0, label=tr.t("chart.target_range")))
    if afib:
        handles.append(
            Line2D(
                [],
                [],
                marker="o",
                ls="none",
                ms=8.5,
                mfc="none",
                mec=AFIB,
                mew=1.1,
                label=tr.t("chart.afib"),
            )
        )
    if marked_events:
        handles.append(
            Line2D([], [], color=EVENT, lw=0.9, ls=(0, (1, 1.5)), label=tr.t("chart.event"))
        )
    # One row fits about seven entries (Slovak labels are the longest); more go on two rows.
    fig.legend(
        handles=handles,
        loc="outside upper center",
        ncol=len(handles) if len(handles) <= 7 else math.ceil(len(handles) / 2),
        handlelength=1.6,
        columnspacing=1.2,
    )
    return _to_png(fig)


# --------------------------------------------------------------------------- categories


def category_chart(analysis: Analysis, tr: Translator) -> bytes:
    """Horizontal bars: number of readings per category, labelled with count and share."""
    items = analysis.categories
    fig = Figure(figsize=(FULL_WIDTH_IN, 0.32 * len(items) + 0.45), layout="constrained")
    ax = fig.subplots()
    _style_axes(ax)
    ax.grid(False)
    positions = list(range(len(items)))[::-1]
    counts = [count for _, count in items]
    ax.barh(positions, counts, height=0.62, color=[c.color for c, _ in items], zorder=2)
    longest = max(counts) or 1
    for y, count in zip(positions, counts, strict=True):
        ax.text(
            count + longest * 0.01,
            y,
            f"{count}  ({tr.percent(analysis.percent(count))})",
            va="center",
            ha="left",
            color=INK,
            fontsize=7.5,
        )
    ax.set_yticks(positions, [tr.category(analysis.scheme, c) for c, _ in items], color=INK)
    ax.set_xlim(0, longest * 1.18)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    return _to_png(fig)


# --------------------------------------------------------------------------- grouped dot/range


def group_chart(
    groups: Sequence[tuple[str, GroupStats]],
    analysis: Analysis,
    tr: Translator,
    height_in: float = 2.5,
    width_in: float = HALF_WIDTH_IN,
) -> bytes:
    """Mean (dot) and min–max range (line) of systolic and diastolic BP per group.

    Used for time-of-day periods and weekdays. A dot plot instead of bars, because
    differences of a few mmHg are invisible on bars that must start at zero.
    """
    fig = Figure(figsize=(width_in, height_in), layout="constrained")
    ax = fig.subplots()
    _style_axes(ax)
    for value in (analysis.home_systolic, analysis.home_diastolic):
        ax.axhline(value, color=INK_SECONDARY, linewidth=0.8, linestyle=(0, (4, 3)), zorder=1)

    offset = 0.14
    for index, (_, stats) in enumerate(groups):
        for stat, color, dx, hollow in (
            (stats.systolic, SYSTOLIC, -offset, False),
            (stats.diastolic, DIASTOLIC, offset, True),
        ):
            if stat is None:
                continue
            ax.vlines(index + dx, stat.min, stat.max, color=color, lw=1.6, alpha=0.45, zorder=2)
            ax.plot(
                index + dx,
                stat.mean,
                "o",
                ms=5,
                zorder=3,
                mfc=SURFACE if hollow else color,
                mec=color if hollow else SURFACE,
                mew=1.2 if hollow else 0.6,
            )

    ax.set_xticks(
        range(len(groups)),
        [f"{label}\n{tr.t('chart.n', n=stats.count)}" for label, stats in groups],
    )
    ax.set_xlim(-0.6, len(groups) - 0.4)
    ax.set_ylabel(tr.t("chart.mmhg"))
    values = [
        v for _, s in groups for st in (s.systolic, s.diastolic) if st for v in (st.min, st.max)
    ]
    values += [analysis.home_systolic, analysis.home_diastolic]
    ax.set_ylim(math.floor((min(values) - 6) / 10) * 10, math.ceil((max(values) + 6) / 10) * 10)
    ax.legend(
        handles=[
            Line2D(
                [], [], marker="o", ms=5, color=SYSTOLIC, mec=SURFACE, label=tr.t("chart.systolic")
            ),
            Line2D(
                [],
                [],
                marker="o",
                ms=5,
                mfc=SURFACE,
                mec=DIASTOLIC,
                mew=1.2,
                color=DIASTOLIC,
                label=tr.t("chart.diastolic"),
            ),
        ],
        loc="lower center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=2,
        handlelength=1.4,
    )
    return _to_png(fig)


def period_chart(analysis: Analysis, tr: Translator, height_in: float = 2.5) -> bytes:
    groups = [(tr.period(period), stats) for period, stats in analysis.periods]
    return group_chart(groups, analysis, tr, height_in)


def weekday_chart(analysis: Analysis, tr: Translator, height_in: float = 2.5) -> bytes:
    groups = [(tr.weekday_short(i), stats) for i, stats in enumerate(analysis.weekdays)]
    return group_chart(groups, analysis, tr, height_in)
