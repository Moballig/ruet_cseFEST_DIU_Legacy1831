"""Validate compiled rule shape/keywords/types (plan §7, Rule Language §1.1-1.4).

Shape: {"when": <node>, "then": {"decision", "reason", "freeze"?}, "stop": bool}.
ops in set, values typed per op, decision/reason enums, freeze only on DECLINE,
nesting <= 5. Invalid -> compiler retries once, then 422 COMPILATION_FAILED.
"""
from __future__ import annotations

from typing import Any

DECISIONS: tuple[str, ...] = ("APPROVE", "HOLD", "DECLINE")
REASONS: tuple[str, ...] = (
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
)
LEAF_OPS: frozenset[str] = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
)
GROUP_OPS: frozenset[str] = frozenset({"all", "any", "not"})
OPS: frozenset[str] = LEAF_OPS | GROUP_OPS


class RuleError(Exception):
    """Compiled rule failed schema validation."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _validate_condition(node: Any, depth: int = 1) -> None:
    if not isinstance(node, dict):
        raise RuleError("condition must be an object")
    if depth > 6:
        raise RuleError("condition nesting exceeds limit")

    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        if len(node) != 1 or not isinstance(node[key], list):
            raise RuleError(f"{key} must have a single list field")
        for child in node[key]:
            _validate_condition(child, depth + 1)
        return

    if "not" in node:
        if len(node) != 1:
            raise RuleError("not must have a single field")
        _validate_condition(node["not"], depth + 1)
        return

    fact = node.get("fact")
    op = node.get("op")
    if not isinstance(fact, str) or not fact:
        raise RuleError("leaf fact must be a non-empty string")
    if not isinstance(op, str) or op not in LEAF_OPS:
        raise RuleError(f"invalid leaf op: {op!r}")

    if op == "is_missing":
        return

    if "value" not in node:
        raise RuleError(f"leaf op {op} requires value")
    val = node["value"]

    if op in ("gt", "gte", "lt", "lte"):
        if not _is_strict_int(val):
            raise RuleError(f"op {op} requires integer value")
    elif op in ("in", "not_in"):
        if not isinstance(val, list):
            raise RuleError(f"op {op} requires array value")
    elif op == "contains_any":
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise RuleError("contains_any requires array of strings")
    elif op in ("eq", "neq"):
        if val is not None and not isinstance(val, (str, int, bool)):
            raise RuleError(f"op {op} requires scalar JSON value")


def validate_rule(rule: dict[str, Any]) -> None:
    """Raise RuleError on the first violation of shape, enums, types, or depth."""
    if not isinstance(rule, dict):
        raise RuleError("rule must be an object")

    if "when" not in rule:
        raise RuleError("missing 'when'")
    _validate_condition(rule["when"])

    then = rule.get("then")
    if not isinstance(then, dict):
        raise RuleError("'then' must be an object")
    decision = then.get("decision")
    reason = then.get("reason")
    if decision not in DECISIONS:
        raise RuleError(f"invalid decision: {decision!r}")
    if reason not in REASONS:
        raise RuleError(f"invalid reason: {reason!r}")
    if "freeze" in then:
        freeze = then["freeze"]
        if not isinstance(freeze, bool):
            raise RuleError("'freeze' must be a boolean")
        if freeze and decision != "DECLINE":
            raise RuleError("freeze=true is only allowed on DECLINE rules")

    if not isinstance(rule.get("stop"), bool):
        raise RuleError("'stop' must be a boolean")


def validate_ruleset(ruleset: dict[str, Any]) -> None:
    """Validate the whole compiled ruleset (version, default, rules list)."""
    if not isinstance(ruleset, dict):
        raise RuleError("ruleset must be an object")
    if not isinstance(ruleset.get("version"), str):
        raise RuleError("ruleset missing string 'version'")
    default = ruleset.get("default")
    if not isinstance(default, dict):
        raise RuleError("ruleset missing 'default'")
    if default.get("decision") not in DECISIONS or default.get("reason") not in REASONS:
        raise RuleError("invalid ruleset default")
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        raise RuleError("ruleset missing 'rules' list")
    for r in rules:
        if not isinstance(r.get("id"), str) or not _is_strict_int(r.get("priority")) or not isinstance(r.get("enabled"), bool):
            raise RuleError("rule metadata invalid")
        validate_rule(r)
