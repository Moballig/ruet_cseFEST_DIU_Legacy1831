"""Processed-event log + indexes by customer/account/card/device/payee (plan §9).

History = valid, non-duplicate, processed events in seq order, any decision;
excludes given-up and invalid events. Features and built-ins read it.
"""
from __future__ import annotations

from typing import Any


class History:
    """Append-only log of processed events with secondary indexes."""

    records: list[dict[str, Any]]
    by_customer: dict[str, list[int]]
    by_account: dict[str, list[int]]
    by_card: dict[str, list[int]]
    by_device: dict[str, list[int]]
    by_payee: dict[str, list[int]]

    def append(self, event: dict[str, Any], *, decision: str) -> None:
        """Store one processed event and update every index."""
        ...

    def query(self, index: str, key: str) -> list[dict[str, Any]]:
        """Events under one index key (index in {customer, account, card, device, payee})."""
        ...
