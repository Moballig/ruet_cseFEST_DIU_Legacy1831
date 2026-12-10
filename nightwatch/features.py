"""Declarative feature registry — every f.* keyword (plan §9).

One spec per keyword:
{kind, types, key, filter, window_min, include_current, empty}
Window: ts in [t-W, t] inclusive; "since" = floor of whole minutes.
Facts are only computed for events that reach pipeline step 4.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from nightwatch.history import History


@dataclass(frozen=True)
class FeatureSpec:
    kind: Literal["count", "distinct", "sum", "max", "last_field", "mins_since"]
    types: tuple[str, ...]
    key: str | None = None
    filter: dict[str, Any] = field(default_factory=dict)
    window_min: int | None = None
    include_current: bool = False
    empty: int | Literal["missing"] = 0


FEATURES: dict[str, FeatureSpec] = {}


def compute(name: str, event: dict[str, Any], history: History) -> Any:
    """One feature for this event; returns empty/missing when nothing matches."""
    ...


def compute_all(names: set[str], event: dict[str, Any], history: History) -> dict[str, Any]:
    """Every f.* keyword read by the live ruleset (plan §9 facts rule)."""
    ...
