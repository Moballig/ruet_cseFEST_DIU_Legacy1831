"""Declarative feature registry — every f.* keyword (plan §9, Rule Language §2).

Window: ts in [t-W, t] inclusive; "since" = floor of whole minutes.
Features are only computed for events that reach pipeline step 4.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Literal

from nightwatch.history import History, get_path, parse_ts

OUTGOING_TYPES: tuple[str, ...] = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

_KEY_TO_INDEX: dict[str, str] = {
    "customer.id": "customer",
    "account_id": "account",
    "card_id": "card",
    "device_id": "device",
    "counterparty.account_id": "payee",
}


@dataclass(frozen=True)
class FeatureSpec:
    kind: Literal["count", "distinct", "sum", "max", "last_field", "mins_since"]
    types: tuple[str, ...]
    key: str
    field: str | None = None
    filter_fn: Callable[[dict[str, Any]], bool] | None = None
    window_min: int | None = None
    include_current: bool = False
    empty: int | None = 0


def _is_failed_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _is_ok_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _is_big_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return isinstance(amt, int) and not isinstance(amt, bool) and amt >= 10000


def _is_small_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return isinstance(amt, int) and not isinstance(amt, bool) and amt <= 100


def _is_new_payee(ev: dict[str, Any]) -> bool:
    return get_path(ev, "counterparty.first_seen") is None


FEATURES: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec(
        kind="distinct", types=("MFS_CASHOUT",), key="account_id", field="agent_id",
        window_min=90, include_current=True, empty=0,
    ),
    "f.bills_20m": FeatureSpec(
        kind="count", types=("BILL_PAY",), key="account_id",
        window_min=20, include_current=False, empty=0,
    ),
    "f.card_30m": FeatureSpec(
        kind="count", types=("CARD_TXN",), key="card_id",
        window_min=30, include_current=False, empty=0,
    ),
    "f.card_cnt_5m": FeatureSpec(
        kind="count", types=("CARD_TXN",), key="card_id",
        window_min=5, include_current=False, empty=0,
    ),
    "f.card_count_10m": FeatureSpec(
        kind="count", types=("CARD_TXN",), key="card_id",
        window_min=10, include_current=False, empty=0,
    ),
    "f.card_max_120m": FeatureSpec(
        kind="max", types=("CARD_TXN",), key="card_id", field="amount",
        window_min=120, include_current=True, empty=None,
    ),
    "f.card_max_30m": FeatureSpec(
        kind="max", types=("CARD_TXN",), key="card_id", field="amount",
        window_min=30, include_current=False, empty=None,
    ),
    "f.card_txn_15m": FeatureSpec(
        kind="count", types=("CARD_TXN",), key="card_id",
        window_min=15, include_current=False, empty=0,
    ),
    "f.cash_count_60m": FeatureSpec(
        kind="count", types=("MFS_CASHOUT",), key="customer.id",
        window_min=60, include_current=False, empty=0,
    ),
    "f.cash_max_45m": FeatureSpec(
        kind="max", types=("MFS_CASHOUT",), key="account_id", field="amount",
        window_min=45, include_current=False, empty=None,
    ),
    "f.cashouts_10m": FeatureSpec(
        kind="count", types=("MFS_CASHOUT",), key="account_id",
        window_min=10, include_current=False, empty=0,
    ),
    "f.cp_senders_30m": FeatureSpec(
        kind="distinct", types=("TRANSFER",), key="counterparty.account_id", field="account_id",
        window_min=30, include_current=True, empty=0,
    ),
    "f.cust_amt_60m": FeatureSpec(
        kind="sum", types=("TRANSFER", "LOGIN"), key="customer.id", field="amount",
        window_min=60, include_current=False, empty=0,
    ),
    "f.dev_big_60m": FeatureSpec(
        kind="count", types=("TRANSFER", "MFS_CASHOUT"), key="device_id",
        filter_fn=_is_big_amount, window_min=60, include_current=False, empty=0,
    ),
    "f.dev_fail_30m": FeatureSpec(
        kind="count", types=("LOGIN",), key="device_id",
        filter_fn=_is_failed_login, window_min=30, include_current=False, empty=0,
    ),
    "f.dev_people_60m": FeatureSpec(
        kind="distinct", types=("LOGIN", "TRANSFER"), key="device_id", field="customer.id",
        window_min=60, include_current=False, empty=0,
    ),
    "f.devices_60m": FeatureSpec(
        kind="distinct", types=("LOGIN",), key="customer.id", field="device_id",
        window_min=60, include_current=False, empty=0,
    ),
    "f.failed_25m": FeatureSpec(
        kind="count", types=("LOGIN",), key="customer.id",
        filter_fn=_is_failed_login, window_min=25, include_current=False, empty=0,
    ),
    **{
        f"f.failed_logins_{n}m": FeatureSpec(
            kind="count", types=("LOGIN",), key="customer.id",
            filter_fn=_is_failed_login, window_min=n, include_current=False, empty=0,
        )
        for n in (20, 30, 45, 60)
    },
    "f.last_memo": FeatureSpec(
        kind="last_field", types=("TRANSFER",), key="account_id", field="memo",
        window_min=None, include_current=False, empty=None,
    ),
    "f.last_out_memo": FeatureSpec(
        kind="last_field", types=("TRANSFER", "MFS_CASHOUT"), key="account_id", field="memo",
        window_min=None, include_current=False, empty=None,
    ),
    "f.last_reset_method": FeatureSpec(
        kind="last_field", types=("PASSWORD_RESET",), key="customer.id", field="method",
        window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_device_change": FeatureSpec(
        kind="mins_since", types=("DEVICE_CHANGE",), key="customer.id",
        window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_fail": FeatureSpec(
        kind="mins_since", types=("LOGIN",), key="customer.id",
        filter_fn=_is_failed_login, window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_login": FeatureSpec(
        kind="mins_since", types=("LOGIN",), key="customer.id",
        filter_fn=_is_ok_login, window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_out": FeatureSpec(
        kind="mins_since", types=OUTGOING_TYPES, key="account_id",
        window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_reset": FeatureSpec(
        kind="mins_since", types=("PASSWORD_RESET",), key="customer.id",
        window_min=None, include_current=False, empty=None,
    ),
    "f.mins_since_sim_swap": FeatureSpec(
        kind="mins_since", types=("SIM_SWAP",), key="customer.id",
        window_min=None, include_current=False, empty=None,
    ),
    "f.new_device": FeatureSpec(
        kind="last_field", types=("DEVICE_CHANGE",), key="customer.id", field="new_device_id",
        window_min=None, include_current=False, empty=None,
    ),
    "f.out_cnt_60m": FeatureSpec(
        kind="count", types=OUTGOING_TYPES, key="account_id",
        window_min=60, include_current=False, empty=0,
    ),
    **{
        f"f.out_count_{n}m": FeatureSpec(
            kind="count", types=OUTGOING_TYPES, key="account_id",
            window_min=n, include_current=False, empty=0,
        )
        for n in (10, 15, 20, 25, 30)
    },
    "f.out_new_sum_90m": FeatureSpec(
        kind="sum", types=("TRANSFER",), key="account_id", field="amount",
        filter_fn=_is_new_payee, window_min=90, include_current=False, empty=0,
    ),
    "f.out_sum_30m_inc": FeatureSpec(
        kind="sum", types=OUTGOING_TYPES, key="account_id", field="amount",
        window_min=30, include_current=True, empty=0,
    ),
    **{
        f"f.out_sum_{n}m": FeatureSpec(
            kind="sum", types=OUTGOING_TYPES, key="account_id", field="amount",
            window_min=n, include_current=False, empty=0,
        )
        for n in (15, 30, 60, 90)
    },
    "f.payers_60m": FeatureSpec(
        kind="distinct", types=("TRANSFER",), key="counterparty.account_id", field="account_id",
        window_min=60, include_current=False, empty=0,
    ),
    "f.senders_15m": FeatureSpec(
        kind="distinct", types=("TRANSFER",), key="counterparty.account_id", field="account_id",
        window_min=15, include_current=True, empty=0,
    ),
    "f.senders_to_cp_60m": FeatureSpec(
        kind="distinct", types=("TRANSFER",), key="counterparty.account_id", field="account_id",
        window_min=60, include_current=True, empty=0,
    ),
    "f.small_card_10m": FeatureSpec(
        kind="count", types=("CARD_TXN",), key="card_id",
        filter_fn=_is_small_amount, window_min=10, include_current=False, empty=0,
    ),
    "f.tr_max_60m": FeatureSpec(
        kind="max", types=("TRANSFER",), key="account_id", field="amount",
        window_min=60, include_current=False, empty=None,
    ),
}


def compute(name: str, event: dict[str, Any], history: History) -> Any:
    """One feature for this event; returns empty/None when nothing matches."""
    spec = FEATURES.get(name)
    if spec is None:
        return None

    key_val = get_path(event, spec.key)
    if key_val is None or not isinstance(key_val, str):
        return None

    t_now = parse_ts(event["ts"])
    t_min = t_now - timedelta(minutes=spec.window_min) if spec.window_min is not None else None

    index_name = _KEY_TO_INDEX[spec.key]
    candidates = history.query(index_name, key_val)

    matched: list[dict[str, Any]] = []
    for rec in candidates:
        ev = rec["event"]
        if ev.get("type") not in spec.types:
            continue
        if spec.filter_fn is not None and not spec.filter_fn(ev):
            continue
        if t_min is not None and not (t_min <= rec["ts_dt"] <= t_now):
            continue
        matched.append(rec)

    if spec.include_current:
        if event.get("type") in spec.types and (spec.filter_fn is None or spec.filter_fn(event)):
            matched.append({"event": event, "ts_dt": t_now})

    if not matched:
        return spec.empty

    if spec.kind == "count":
        return len(matched)

    if spec.kind == "distinct":
        seen: set[tuple[type, Any]] = set()
        assert spec.field is not None
        for rec in matched:
            v = get_path(rec["event"], spec.field)
            if v is not None:
                seen.add((type(v), v))
        return len(seen)

    if spec.kind == "sum":
        assert spec.field is not None
        total = 0
        for rec in matched:
            v = get_path(rec["event"], spec.field)
            if isinstance(v, int) and not isinstance(v, bool):
                total += v
        return total

    if spec.kind == "max":
        assert spec.field is not None
        vals = [
            v
            for rec in matched
            if isinstance((v := get_path(rec["event"], spec.field)), int) and not isinstance(v, bool)
        ]
        return max(vals) if vals else spec.empty

    if spec.kind == "last_field":
        assert spec.field is not None
        return get_path(matched[-1]["event"], spec.field)

    if spec.kind == "mins_since":
        return int((t_now - matched[-1]["ts_dt"]).total_seconds() // 60)

    return spec.empty


def compute_all(names: set[str], event: dict[str, Any], history: History) -> dict[str, Any]:
    """Every f.* keyword read by the live ruleset (plan §9 facts rule)."""
    return {name: compute(name, event, history) for name in names if name in FEATURES}
