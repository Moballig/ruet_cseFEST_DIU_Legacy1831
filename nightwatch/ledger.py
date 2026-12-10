"""Balances, reservations, holds, freezes, hold-capacity buckets (plan §6).

One process, one worker: this state is memory-only and must never be split
across workers (plan §1).
"""
from __future__ import annotations


class Ledger:
    """Per-night money state keyed by account_id."""

    def available(self, account_id: str) -> int | None:
        """Available balance before the event; None if the account is unknown."""
        ...

    def credit(self, account_id: str, amount: int) -> None:
        """Money-in credits even while frozen (plan §6.1)."""
        ...

    def debit(self, account_id: str, amount: int) -> bool:
        """APPROVE debits; False if it would overdraw (plan §6.7)."""
        ...

    def reserve(self, account_id: str, amount: int, hold_id: str) -> None:
        """HOLD reserves the amount."""
        ...

    def release(self, hold_id: str) -> None:
        """FRAUD verdict releases an open hold (plan §6 ANALYST_VERDICT)."""
        ...

    def capture(self, hold_id: str) -> None:
        """LEGIT verdict captures an open hold; INTERNAL also credits the receiver."""
        ...

    def freeze(self, account_id: str) -> None:
        """Freeze for the night when a matched DECLINE rule has freeze: true (plan §6.6)."""
        ...

    def is_frozen(self, account_id: str) -> bool: ...

    def hold_hour_full(self, account_id: str, ts: str, capacity: int) -> bool:
        """True when (date, hour of ts in Dhaka) already has hold_capacity_per_hour holds."""
        ...

    def count_hold(self, account_id: str, ts: str) -> None:
        """Record one final HOLD into its hourly bucket (plan §6.5)."""
        ...
