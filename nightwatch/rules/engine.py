"""Condition evaluation + ruleset evaluation (plan §8, Rule Language §1.3-1.4).

Enabled rules only, sorted by (priority, id) codepoint order; record every match;
a matching stop rule ends evaluation. No match -> default.decision + [default.reason]
with matched_rules: [].
Leaf semantics: any op except is_missing is false when the fact is missing/null/
wrong type (including neq, not_in); `not` then flips it. all([]) is true, any([]) false.
eq/neq require the same JSON type (bool != int); comparisons need ints, not bools.
"""
from __future__ import annotations

import unicodedata
from typing import Any

from nightwatch.rules.keywords import KEYWORDS

RuleSet = dict[str, Any]

_SEVERITY = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _same_json_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool):
        return isinstance(b, bool)
    if isinstance(a, int):
        return isinstance(b, int) and not isinstance(b, bool)
    if isinstance(a, str):
        return isinstance(b, str)
    return False


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def evaluate(ruleset: RuleSet, facts: dict[str, Any]) -> dict[str, Any]:
    """-> {"decision", "reason_codes", "matched_rules", "freeze"}."""
    enabled = [r for r in ruleset.get("rules", []) if r.get("enabled", True)]
    enabled.sort(key=lambda r: (r["priority"], r["id"]))

    matches: list[dict[str, Any]] = []
    for rule in enabled:
        if eval_condition(rule["when"], facts):
            matches.append(rule)
            if rule.get("stop"):
                break

    return combine(matches, ruleset["default"])


def eval_condition(node: dict[str, Any], facts: dict[str, Any]) -> bool:
    """One all/any/not/leaf node against the fact dict."""
    if "all" in node:
        return all(eval_condition(c, facts) for c in node["all"])
    if "any" in node:
        return any(eval_condition(c, facts) for c in node["any"])
    if "not" in node:
        return not eval_condition(node["not"], facts)

    fact_name = node["fact"]
    op = node["op"]

    # Anything not in the keyword table counts as missing (Rule Language §1.4-1.5).
    val = facts.get(fact_name) if fact_name in KEYWORDS else None

    if op == "is_missing":
        return val is None
    if val is None:
        return False

    target = node.get("value")
    if op == "eq":
        return _same_json_type(val, target) and val == target
    if op == "neq":
        return _same_json_type(val, target) and val != target
    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_strict_int(val) and _is_strict_int(target)):
            return False
        if op == "gt":
            return val > target
        if op == "gte":
            return val >= target
        if op == "lt":
            return val < target
        return val <= target
    if op == "in":
        return isinstance(target, list) and any(
            _same_json_type(val, elem) and val == elem for elem in target
        )
    if op == "not_in":
        return isinstance(target, list) and not any(
            _same_json_type(val, elem) and val == elem for elem in target
        )
    if op == "contains_any":
        if not isinstance(val, str) or not isinstance(target, list):
            return False
        norm_val = _norm(val)
        return any(isinstance(elem, str) and _norm(elem) in norm_val for elem in target)
    return False


def combine(matches: list[dict[str, Any]], default: dict[str, Any]) -> dict[str, Any]:
    """Multiple matched rules -> final decision (most severe: DECLINE > HOLD > APPROVE),
    reason_codes in evaluation order, de-duplicated, dropping NONE when a fraud reason exists.
    Freeze applies iff final decision is DECLINE and any matched DECLINE rule has freeze=true."""
    if not matches:
        return {
            "decision": default["decision"],
            "reason_codes": [default["reason"]],
            "matched_rules": [],
            "freeze": False,
        }

    decision = max((r["then"]["decision"] for r in matches), key=lambda d: _SEVERITY[d])
    matched_rules = [r["id"] for r in matches]

    seen: set[str] = set()
    reasons: list[str] = []
    for r in matches:
        rc = r["then"]["reason"]
        if rc not in seen:
            seen.add(rc)
            reasons.append(rc)
    non_none = [rc for rc in reasons if rc != "NONE"]
    reason_codes = non_none if non_none else ["NONE"]

    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and bool(r["then"].get("freeze", False))
        for r in matches
    )
    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "freeze": freeze,
    }
