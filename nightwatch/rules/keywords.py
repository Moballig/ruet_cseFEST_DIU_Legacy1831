"""Keyword table — single source of truth for every fact name (plan §7).

Maps each f.* / account.* / txn.* / counterparty.* keyword to its value type.
Same meaning with different windows is a different keyword (failed_25m vs
failed_logins_{N}m, out_cnt_60m vs out_count_{N}m, card_cnt_5m/card_count_10m/
card_txn_15m/card_30m). Include-current vs not is a different keyword
(out_sum_30m vs out_sum_30m_inc, payers_60m vs senders_to_cp_60m).
Anything not in this table compiles to undefined.<name> and evaluates as missing —
never approximate (plan §7).
"""
from __future__ import annotations

KEYWORDS: dict[str, tuple[str, ...]] = {}
