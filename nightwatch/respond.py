"""Response builder + explanation string (plan §10, Problem Statement §8).

Money events carry: decision, reason_codes, matched_rules, actions, balance_after,
facts, explanation. Non-money events and SESSION_START/RULES_UPDATE return plain ACK.
"""
from __future__ import annotations

import json
from typing import Any


def ack() -> dict[str, Any]:
    """{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _fmt_fact(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def build_explanation(
    decision: str,
    matched_rules: list[str],
    facts: dict[str, Any],
    *,
    reason_codes: list[str] | None = None,
) -> str:
    """e.g. "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ..."."""
    reasons_str = ", ".join(reason_codes or [])
    if matched_rules:
        head = f"{decision} by {', '.join(matched_rules)} ({reasons_str})"
    elif reasons_str:
        head = f"{decision} ({reasons_str})"
    else:
        head = decision

    if facts:
        facts_str = ", ".join(f"{k}={_fmt_fact(v)}" for k, v in facts.items())
        return f"{head}; facts: {facts_str}."
    return f"{head}."


def money_response(
    *,
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    actions: list[dict[str, Any]],
    balance_after: int,
    facts: dict[str, Any],
) -> dict[str, Any]:
    """Full money-event body; explanation is added by build_explanation()."""
    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": balance_after,
        "facts": facts,
        "explanation": build_explanation(
            decision, matched_rules, facts, reason_codes=reason_codes
        ),
    }


def error(code: str) -> dict[str, str]:
    """Body for every 400/409/422: {"error": "<CODE>"} (problem statement §8.4)."""
    return {"error": code}
