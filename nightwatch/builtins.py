"""Built-in facts: account.*, txn.*, counterparty.* (plan §9, Rule Language §2).

Money-out only for account.*/txn.*; counterparty.* is transfer-only.
txn.hour and counterparty.first_seen_days use the Dhaka calendar.
txn.amount_pct_of_monthly_avg = amount * 100 // max(1, avg).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from nightwatch.history import History, parse_ts
from nightwatch.ledger import Ledger

MONEY_OUT_TYPES: frozenset[str] = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def account_facts(event: dict[str, Any], ledger: Ledger) -> dict[str, Any]:
    """account.balance = available balance before the event (money-out only)."""
    if event.get("type") not in MONEY_OUT_TYPES:
        return {}
    bal = ledger.available(event["account_id"])
    return {"account.balance": bal} if bal is not None else {}


def txn_facts(event: dict[str, Any], history: History) -> dict[str, Any]:
    """txn.hour, txn.geo_is_home (only events with geo), txn.amount_pct_of_monthly_avg."""
    if event.get("type") not in MONEY_OUT_TYPES:
        return {}
    out: dict[str, Any] = {
        "txn.hour": int(event["ts"][11:13]),
        "txn.amount_pct_of_monthly_avg": (
            event["amount"] * 100 // max(1, event["customer"]["avg_monthly_out"])
        ),
    }
    if "geo" in event and event["geo"] is not None:
        out["txn.geo_is_home"] = event["geo"] == event["customer"]["home_geo"]
    return out


def counterparty_facts(event: dict[str, Any], history: History) -> dict[str, Any]:
    """counterparty.is_new / first_seen_days / confirmed_fraud / mins_since_beneficiary_add."""
    if event.get("type") != "TRANSFER":
        return {}
    cp = event["counterparty"]
    first_seen = cp["first_seen"]
    out: dict[str, Any] = {
        "counterparty.is_new": first_seen is None,
        "counterparty.confirmed_fraud": cp["account_id"] in history.confirmed_fraud_payees,
    }
    ts_dt = parse_ts(event["ts"])
    if first_seen is not None:
        fs_date = date.fromisoformat(first_seen)
        out["counterparty.first_seen_days"] = (ts_dt.date() - fs_date).days

    cust_id = event["customer"]["id"]
    payee_acct = cp["account_id"]
    latest_add_dt = None
    for rec in history.query("customer", cust_id):
        ev = rec["event"]
        if ev.get("type") == "BENEFICIARY_ADD" and ev["beneficiary"]["account_id"] == payee_acct:
            latest_add_dt = rec["ts_dt"]
    if latest_add_dt is not None:
        out["counterparty.mins_since_beneficiary_add"] = int(
            (ts_dt - latest_add_dt).total_seconds() // 60
        )
    return out


def compute(event: dict[str, Any], *, ledger: Ledger, history: History) -> dict[str, Any]:
    """All built-in facts that apply to this event type; missing ones are absent."""
    facts: dict[str, Any] = {}
    facts.update(account_facts(event, ledger))
    facts.update(txn_facts(event, history))
    facts.update(counterparty_facts(event, history))
    return facts
