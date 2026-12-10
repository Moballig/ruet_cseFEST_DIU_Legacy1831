"""Condition evaluation + ruleset evaluation (plan §8).

Enabled rules only, sorted by (priority, id) codepoint order; record every match;
a matching stop rule ends evaluation. No match -> default.decision + [default.reason]
with matched_rules: [].
Leaf semantics: any op except is_missing is false when the fact is missing/null/
wrong type (including neq, not_in); `not` then flips it. all([]) is true, any([]) false.
eq/neq require the same JSON type (bool != int); comparisons need ints, not bools.
"""
from __future__ import annotations

from typing import Any

RuleSet = dict[str, Any]


def evaluate(ruleset: RuleSet, facts: dict[str, Any]) -> dict[str, Any]:
    """-> {"decision", "reason_codes", "matched_rules"}; combine() isolates §13 policy."""
    ...


def eval_condition(node: dict[str, Any], facts: dict[str, Any]) -> bool:
    """One all/any/not/leaf node against the fact dict."""
    ...


def combine(matches: list[dict[str, Any]], default: dict[str, Any]) -> dict[str, Any]:
    """Multiple matched rules -> final decision (assumed most severe: DECLINE > HOLD > APPROVE),
    reason_codes de-duplicated in evaluation order. Plan §13 open decision — keep isolated here."""
    ...
