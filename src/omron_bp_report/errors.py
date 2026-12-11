"""Errors and warnings with translatable message codes.

Library code never builds user-facing sentences. It raises :class:`AppError` or
returns :class:`Issue` objects that carry a message *code* and parameters. The
CLI translates them with ``t("error.<code>", **params)`` or
``t("warning.<code>", **params)``, so every message is available in all
supported languages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Issue:
    """A non-fatal problem found while loading config or data."""

    code: str
    params: dict[str, Any] = field(default_factory=dict)


class AppError(Exception):
    """A fatal, user-facing error (bad input file, invalid config, ...)."""

    def __init__(self, code: str, **params: Any) -> None:
        self.code = code
        self.params = params
        detail = ", ".join(f"{k}={v!r}" for k, v in params.items())
        super().__init__(f"{code}({detail})" if detail else code)
