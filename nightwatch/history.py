"""Processed-event log + indexes by customer/account/card/device/payee (plan §9).

History = valid, non-duplicate, processed events in seq order, any decision;
excludes given-up and invalid events. Features and built-ins read it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

DHAKA_TZ = timezone(timedelta(hours=6))


def parse_ts(ts: str) -> datetime:
    """Parse YYYY-MM-DDTHH:MM:SS+06:00 into an aware datetime."""
    return datetime.fromisoformat(ts)


def get_path(obj: dict[str, Any], dotted: str) -> Any:
    """Read dotted path like 'customer.id' from an event; None if absent/null."""
    cur: Any = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


class History:
    """Append-only log of processed events with secondary indexes."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.by_seq: dict[int, dict[str, Any]] = {}
        self.by_customer: dict[str, list[int]] = {}
        self.by_account: dict[str, list[int]] = {}
        self.by_card: dict[str, list[int]] = {}
        self.by_device: dict[str, list[int]] = {}
        self.by_payee: dict[str, list[int]] = {}
        self.confirmed_fraud_payees: set[str] = set()

    def append(self, event: dict[str, Any], *, decision: str) -> None:
        """Store one processed event and update every index."""
        idx = len(self.records)
        rec = {
            "event": event,
            "decision": decision,
            "ts_dt": parse_ts(event["ts"]),
        }
        self.records.append(rec)
        self.by_seq[event["seq"]] = rec

        cust_id = get_path(event, "customer.id")
        if isinstance(cust_id, str):
            self.by_customer.setdefault(cust_id, []).append(idx)

        acct_id = event.get("account_id")
        if isinstance(acct_id, str):
            self.by_account.setdefault(acct_id, []).append(idx)

        card_id = event.get("card_id")
        if isinstance(card_id, str):
            self.by_card.setdefault(card_id, []).append(idx)

        dev_id = event.get("device_id")
        if isinstance(dev_id, str):
            self.by_device.setdefault(dev_id, []).append(idx)

        payee_id = get_path(event, "counterparty.account_id")
        if isinstance(payee_id, str):
            self.by_payee.setdefault(payee_id, []).append(idx)

    def query(self, index: str, key: str) -> list[dict[str, Any]]:
        """Records under one index key (index in {customer, account, card, device, payee})."""
        mapping = {
            "customer": self.by_customer,
            "account": self.by_account,
            "card": self.by_card,
            "device": self.by_device,
            "payee": self.by_payee,
        }.get(index)
        if mapping is None:
            return []
        return [self.records[i] for i in mapping.get(key, ())]

    def get_by_seq(self, seq: int) -> dict[str, Any] | None:
        return self.by_seq.get(seq)

    def mark_confirmed_fraud(self, payee_account_id: str) -> None:
        self.confirmed_fraud_payees.add(payee_account_id)
