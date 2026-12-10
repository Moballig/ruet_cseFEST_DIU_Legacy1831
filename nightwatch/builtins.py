"""Built-in facts: account.*, txn.*, counterparty.* (plan §9).

Money-out only for account.*/txn.*; counterparty.* is transfer-only.
txn.hour and counterparty.first_seen_days use the Dhaka calendar.
txn.amount_pct_of_monthly_avg = amount * 100 // max(1, avg).
"""
from __future__ import annotations

from typing import Any

from nightwatch.history import History
from nightwatch.ledger import Ledger


def account_facts(event: dict[str, Any], ledger: Ledger) -> dict[str, Any]:
    """account.balance = available balance before the event."""
    ...


def txn_facts(event: dict[str, Any], history: History) -> dict[str, Any]:
    """txn.hour, txn.geo_is_home (only events with geo), txn.amount_pct_of_monthly_avg."""
    ...


def counterparty_facts(event: dict[str, Any], history: History) -> dict[str, Any]:
    """counterparty.is_new / first_seen_days / confirmed_fraud / mins_since_beneficiary_add."""
    ...


def compute(event: dict[str, Any], *, ledger: Ledger, history: History) -> dict[str, Any]:
    """All built-in facts that apply to this event type; missing ones are absent."""
    ...
