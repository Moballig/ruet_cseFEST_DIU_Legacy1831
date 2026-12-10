"""Response builder + explanation string (plan §10).

Money events carry: decision, reason_codes, matched_rules, actions, balance_after,
facts, explanation. Steps 2/3 answers and non-money events are plain ACK.
"""
from __future__ import annotations

from typing import Any


def ack() -> dict[str, Any]:
    """{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def money_response(
    *,
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    actions: list[str],
    balance_after: int,
    facts: dict[str, Any],
) -> dict[str, Any]:
    """Full money-event body; explanation is added by build_explanation()."""
    ...


def build_explanation(decision: str, matched_rules: list[str], facts: dict[str, Any]) -> str:
    """e.g. "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ...\"."""
    ...


def error(code: str) -> dict[str, str]:
    """Body for every 400/409/422: {"error": "<CODE>"} (problem statement §8.4)."""
    return {"error": code}
