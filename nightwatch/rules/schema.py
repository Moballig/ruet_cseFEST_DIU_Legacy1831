"""Validate compiled rule shape/keywords/types (plan §7).

Shape: {"when": <node>, "then": {"decision", "reason", "freeze"}, "stop": bool}.
ops in set, values typed per op, decision/reason enums, freeze only on DECLINE,
nesting <= 5. Invalid -> compiler retries once, then 422 COMPILATION_FAILED.
"""
from __future__ import annotations

from typing import Any

from nightwatch.rules.keywords import KEYWORDS

DECISIONS: tuple[str, ...] = ("APPROVE", "HOLD", "DECLINE")
OPS: frozenset[str] = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing", "all", "any", "not"}
)


class RuleError(Exception):
    """Compiled rule failed schema validation."""

    def __init__(self, detail: str) -> None: ...


def validate_rule(rule: dict[str, Any]) -> None:
    """Raise RuleError on the first violation of shape, enums, types, or depth."""
    ...


def validate_ruleset(ruleset: dict[str, Any]) -> None:
    """Validate the whole compiled ruleset (version, default, rules list)."""
    ...
