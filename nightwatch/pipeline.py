"""Pipeline steps 1-7 (plan §6) + ANALYST_VERDICT handling.

1 money-in -> credit+APPROVE | 2 frozen -> DECLINE | 3 available < amount ->
4 rule engine -> 5 hold capacity -> 6 freeze on matched DECLINE with freeze:true ->
7 apply and set balance_after. Steps 2/3 answer with empty matched_rules/actions/facts.
Never adds fraud logic of its own: the rule text is enforced exactly (plan §1).
"""
from __future__ import annotations

from typing import Any

from nightwatch.builtins import compute as compute_builtins
from nightwatch.features import compute_all as compute_features
from nightwatch.history import History
from nightwatch.ledger import Ledger
from nightwatch.respond import ack, money_response
from nightwatch.rules.engine import RuleSet, evaluate

MONEY_IN: frozenset[str] = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT: frozenset[str] = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def run(event: dict[str, Any], *, ledger: Ledger, history: History, ruleset: RuleSet) -> dict[str, Any]:
    """One event through steps 1-7; non-money events get plain ACK but still enter history."""
    ...


def apply_verdict(event: dict[str, Any], *, ledger: Ledger, history: History) -> dict[str, Any]:
    """ANALYST_VERDICT (always ACK): release/capture open holds, mark confirmed fraud (plan §6)."""
    ...


def hold_bucket_full(ledger: Ledger, account_id: str, ts: str, capacity: int) -> bool:
    """Hourly hold-capacity check (Dhaka hour); counted only on final HOLD (plan §6.5)."""
    ...
