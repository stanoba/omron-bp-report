"""Personal blood pressure target range.

Guidelines do not change the BP *categories* with age, but they do change the
treatment *targets*. The built-in presets follow the 2023 ESH Guidelines
(office BP targets for treated patients):

* 18–64 years: systolic 120–129, diastolic 70–79 mmHg
* 65–79 years: systolic 130–139, diastolic 70–79 mmHg
* 80 years and older: systolic 140–150, diastolic 70–79 mmHg

They are applied to home readings as an approximation. The physician can
override any value in the config (``[targets]``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from omron_bp_report.errors import Issue


class TargetPosition(StrEnum):
    BELOW = "below"
    WITHIN = "within"
    ABOVE = "above"


@dataclass(frozen=True, slots=True)
class TargetRange:
    systolic_min: int | None
    systolic_max: int | None
    diastolic_min: int | None
    diastolic_max: int | None
    source: str
    """``esh2023_18_64``, ``esh2023_65_79``, ``esh2023_80_plus`` or ``custom``."""

    def position(self, systolic: int, diastolic: int) -> TargetPosition:
        """Above when any value exceeds a maximum, below when any is under a minimum."""
        if (self.systolic_max is not None and systolic > self.systolic_max) or (
            self.diastolic_max is not None and diastolic > self.diastolic_max
        ):
            return TargetPosition.ABOVE
        if (self.systolic_min is not None and systolic < self.systolic_min) or (
            self.diastolic_min is not None and diastolic < self.diastolic_min
        ):
            return TargetPosition.BELOW
        return TargetPosition.WITHIN


ESH_2023_PRESETS: tuple[tuple[int, int | None, TargetRange], ...] = (
    (0, 64, TargetRange(120, 129, 70, 79, "esh2023_18_64")),
    (65, 79, TargetRange(130, 139, 70, 79, "esh2023_65_79")),
    (80, None, TargetRange(140, 150, 70, 79, "esh2023_80_plus")),
)

OVERRIDE_FIELDS = ("systolic_min", "systolic_max", "diastolic_min", "diastolic_max")


def preset_for_age(age: int | None) -> TargetRange:
    if age is None:
        return ESH_2023_PRESETS[0][2]
    for low, high, target in ESH_2023_PRESETS:
        if age >= low and (high is None or age <= high):
            return target
    raise AssertionError("unreachable")  # pragma: no cover


def resolve_target(
    mode: str, age: int | None, overrides: dict[str, int | None]
) -> tuple[TargetRange, list[Issue]]:
    """Pick the target range.

    ``auto``: ESH 2023 preset for the patient's age; values set in ``overrides``
    replace the preset values. ``custom``: only the values from ``overrides``
    (a missing value means "no limit").
    """
    issues: list[Issue] = []
    given = {k: v for k, v in overrides.items() if k in OVERRIDE_FIELDS and v is not None}
    if mode == "custom":
        values = {k: given.get(k) for k in OVERRIDE_FIELDS}
        return TargetRange(**values, source="custom"), issues

    if age is None:
        issues.append(Issue("target_without_age"))
    elif age < 18:
        issues.append(Issue("target_under_18", {"age": age}))
    target = preset_for_age(age)
    if given:
        target = replace(target, **given, source=f"{target.source}_modified")
    return target, issues
