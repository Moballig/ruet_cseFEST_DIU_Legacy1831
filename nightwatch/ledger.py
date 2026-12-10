"""Balances, reservations, holds, freezes, hold-capacity buckets (plan §6).

One process, one worker: this state is memory-only and must never be split
across workers (plan §1).
"""
from __future__ import annotations

from typing import Any


class Ledger:
    """Per-night money state keyed by account_id."""

    def __init__(self, accounts: list[dict[str, Any]] | None = None) -> None:
        self.balances: dict[str, int] = {}
        self.frozen: set[str] = set()
        self.open_holds: dict[int, dict[str, Any]] = {}
        self.hold_counts: dict[tuple[str, int], int] = {}
        for acc in accounts or ():
            self.balances[acc["account_id"]] = acc["balance"]

    def has_account(self, account_id: str) -> bool:
        return account_id in self.balances

    def available(self, account_id: str) -> int | None:
        """Available balance before the event; None if the account is unknown."""
        return self.balances.get(account_id)

    def credit(self, account_id: str, amount: int) -> None:
        """Money-in credits even while frozen (plan §6.1)."""
        self.balances[account_id] += amount

    def debit(self, account_id: str, amount: int) -> bool:
        """APPROVE debits; False if it would overdraw (plan §6.7)."""
        bal = self.balances.get(account_id)
        if bal is None or bal < amount:
            return False
        self.balances[account_id] = bal - amount
        return True

    def reserve(
        self,
        account_id: str,
        amount: int,
        hold_id: int,
        *,
        receiver_id: str | None = None,
    ) -> None:
        """HOLD reserves the amount, lowering available balance until analyst decides."""
        self.balances[account_id] -= amount
        self.open_holds[hold_id] = {
            "account_id": account_id,
            "amount": amount,
            "receiver_id": receiver_id,
        }

    def release(self, hold_id: int) -> bool:
        """FRAUD verdict releases an open hold (plan §6 ANALYST_VERDICT)."""
        hold = self.open_holds.pop(hold_id, None)
        if hold is None:
            return False
        self.balances[hold["account_id"]] += hold["amount"]
        return True

    def capture(self, hold_id: int) -> bool:
        """LEGIT verdict captures an open hold; INTERNAL also credits the receiver."""
        hold = self.open_holds.pop(hold_id, None)
        if hold is None:
            return False
        if hold["receiver_id"] is not None:
            self.balances[hold["receiver_id"]] += hold["amount"]
        return True

    def freeze(self, account_id: str) -> None:
        """Freeze for the night when a matched DECLINE rule has freeze: true (plan §6.6)."""
        self.frozen.add(account_id)

    def is_frozen(self, account_id: str) -> bool:
        return account_id in self.frozen

    @staticmethod
    def _dhaka_hour_key(ts: str) -> tuple[str, int]:
        # Timestamps are YYYY-MM-DDTHH:MM:SS+06:00 (already Dhaka time).
        return (ts[:10], int(ts[11:13]))

    def hold_hour_full(self, ts: str, capacity: int) -> bool:
        """True when session-wide (date, hour of ts in Dhaka) already has capacity holds."""
        return self.hold_counts.get(self._dhaka_hour_key(ts), 0) >= capacity

    def count_hold(self, ts: str) -> None:
        """Record one final HOLD into its session-wide hourly bucket (plan §6.5)."""
        key = self._dhaka_hour_key(ts)
        self.hold_counts[key] = self.hold_counts.get(key, 0) + 1
