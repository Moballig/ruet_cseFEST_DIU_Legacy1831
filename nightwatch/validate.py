"""Static schema checks -> 400 codes (plan §5), plus ApiError (problem statement §8.4).

Order of checks: MALFORMED_JSON (in app.py) -> envelope MISSING_FIELD/INVALID_FIELD ->
UNKNOWN_TYPE -> type-specific MISSING_FIELD/INVALID_FIELD -> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT.
Invalid events (400) are not stored and never take a seq turn.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from nightwatch.ledger import Ledger
from nightwatch.rules.schema import DECISIONS, REASONS

MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
STALE_SEQ = "STALE_SEQ"
COMPILATION_FAILED = "COMPILATION_FAILED"

EVENT_TYPES: frozenset[str] = frozenset(
    {
        "ANALYST_VERDICT",
        "BENEFICIARY_ADD",
        "BILL_PAY",
        "CARD_TXN",
        "DEVICE_CHANGE",
        "LOGIN",
        "MFS_CASHOUT",
        "PASSWORD_RESET",
        "REMITTANCE_IN",
        "RULES_UPDATE",
        "SALARY_CREDIT",
        "SESSION_END",
        "SESSION_START",
        "SIM_SWAP",
        "TRANSFER",
    }
)

MONEY_TYPES: frozenset[str] = frozenset(
    {"SALARY_CREDIT", "REMITTANCE_IN", "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
)

_RAILS: frozenset[str] = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
_ENTRY_MODES: frozenset[str] = frozenset({"ONLINE", "POS"})
_VERDICTS: frozenset[str] = frozenset({"FRAUD", "LEGIT"})
_SEGMENTS: frozenset[str] = frozenset(
    {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
)
_AGE_BANDS: frozenset[str] = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ApiError(Exception):
    """Machine-readable failure: HTTP status + code. Raised by validate, session, compiler."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _req_str(obj: dict[str, Any], key: str) -> str:
    if key not in obj or obj[key] is None:
        raise ApiError(MISSING_FIELD, 400)
    val = obj[key]
    if not isinstance(val, str):
        raise ApiError(INVALID_FIELD, 400)
    return val


def _req_int(obj: dict[str, Any], key: str, *, min_val: int | None = None) -> int:
    if key not in obj or obj[key] is None:
        raise ApiError(MISSING_FIELD, 400)
    val = obj[key]
    if not _is_int(val):
        raise ApiError(INVALID_FIELD, 400)
    if min_val is not None and val < min_val:
        raise ApiError(INVALID_FIELD, 400)
    return val


def _req_ts(obj: dict[str, Any], key: str) -> None:
    s = _req_str(obj, key)
    if not _TS_RE.match(s):
        raise ApiError(INVALID_FIELD, 400)
    try:
        datetime.fromisoformat(s)
    except ValueError as exc:
        raise ApiError(INVALID_FIELD, 400) from exc


def _req_dict(obj: dict[str, Any], key: str) -> dict[str, Any]:
    if key not in obj or obj[key] is None:
        raise ApiError(MISSING_FIELD, 400)
    val = obj[key]
    if not isinstance(val, dict):
        raise ApiError(INVALID_FIELD, 400)
    return val


def _validate_customer(event: dict[str, Any]) -> None:
    cust = _req_dict(event, "customer")
    _req_str(cust, "id")
    seg = _req_str(cust, "segment")
    if seg not in _SEGMENTS:
        raise ApiError(INVALID_FIELD, 400)
    age = _req_str(cust, "age_band")
    if age not in _AGE_BANDS:
        raise ApiError(INVALID_FIELD, 400)
    _req_int(cust, "account_age_days", min_val=0)
    _req_int(cust, "last_active_days", min_val=0)
    _req_int(cust, "avg_monthly_out", min_val=0)
    _req_str(cust, "home_geo")


def _validate_rules_obj(rules_obj: dict[str, Any]) -> None:
    _req_str(rules_obj, "version")
    default = _req_dict(rules_obj, "default")
    if _req_str(default, "decision") not in DECISIONS:
        raise ApiError(INVALID_FIELD, 400)
    if _req_str(default, "reason") not in REASONS:
        raise ApiError(INVALID_FIELD, 400)
    if "rules" not in rules_obj or rules_obj["rules"] is None:
        raise ApiError(MISSING_FIELD, 400)
    rules_list = rules_obj["rules"]
    if not isinstance(rules_list, list):
        raise ApiError(INVALID_FIELD, 400)
    for r in rules_list:
        if not isinstance(r, dict):
            raise ApiError(INVALID_FIELD, 400)
        _req_str(r, "id")
        _req_int(r, "priority")
        if "enabled" not in r or r["enabled"] is None:
            raise ApiError(MISSING_FIELD, 400)
        if not isinstance(r["enabled"], bool):
            raise ApiError(INVALID_FIELD, 400)
        _req_str(r, "text")


def _validate_memo(event: dict[str, Any]) -> None:
    if "memo" in event and event["memo"] is not None and not isinstance(event["memo"], str):
        raise ApiError(INVALID_FIELD, 400)


def validate_event(event: dict[str, Any]) -> None:
    """Raise ApiError(400) on the first schema violation; ignore unknown extra fields."""
    _req_str(event, "session_id")
    _req_int(event, "seq", min_val=1)
    etype = _req_str(event, "type")
    if etype not in EVENT_TYPES:
        raise ApiError(UNKNOWN_TYPE, 400)
    _req_ts(event, "ts")
    _req_ts(event, "received_at")

    if etype == "SESSION_END":
        return

    if etype == "SESSION_START":
        cfg = _req_dict(event, "config")
        _req_ts(cfg, "night_start")
        _req_ts(cfg, "night_end")
        _req_int(cfg, "hold_capacity_per_hour", min_val=0)
        _req_int(cfg, "gap_timeout_ms", min_val=0)
        if "accounts" not in cfg or cfg["accounts"] is None:
            raise ApiError(MISSING_FIELD, 400)
        if not isinstance(cfg["accounts"], list):
            raise ApiError(INVALID_FIELD, 400)
        for acc in cfg["accounts"]:
            if not isinstance(acc, dict):
                raise ApiError(INVALID_FIELD, 400)
            _req_str(acc, "account_id")
            _req_str(acc, "customer_id")
            _req_int(acc, "balance")
        _validate_rules_obj(_req_dict(cfg, "rules"))
        return

    if etype == "RULES_UPDATE":
        _validate_rules_obj(_req_dict(event, "rules"))
        return

    if etype == "ANALYST_VERDICT":
        _req_int(event, "ref_seq", min_val=1)
        if _req_str(event, "verdict") not in _VERDICTS:
            raise ApiError(INVALID_FIELD, 400)
        return

    _validate_customer(event)

    if etype == "SIM_SWAP":
        return

    if etype == "BENEFICIARY_ADD":
        ben = _req_dict(event, "beneficiary")
        _req_str(ben, "account_id")
        _req_str(ben, "bank")
        _req_str(ben, "name")
        return

    if etype == "DEVICE_CHANGE":
        _req_str(event, "old_device_id")
        _req_str(event, "new_device_id")
        return

    if etype == "LOGIN":
        _req_str(event, "device_id")
        _req_str(event, "geo")
        if "success" not in event or event["success"] is None:
            raise ApiError(MISSING_FIELD, 400)
        if not isinstance(event["success"], bool):
            raise ApiError(INVALID_FIELD, 400)
        return

    if etype == "PASSWORD_RESET":
        _req_str(event, "device_id")
        _req_str(event, "method")
        return

    # Money events
    _req_str(event, "account_id")
    _req_int(event, "amount", min_val=1)

    if etype == "SALARY_CREDIT":
        _req_str(event, "source")
    elif etype == "REMITTANCE_IN":
        _req_str(event, "source_country")
    elif etype == "BILL_PAY":
        _req_str(event, "biller_category")
    elif etype == "CARD_TXN":
        _req_str(event, "card_id")
        merch = _req_dict(event, "merchant")
        _req_str(merch, "id")
        _req_str(merch, "category")
        _req_str(merch, "country")
        if _req_str(event, "entry_mode") not in _ENTRY_MODES:
            raise ApiError(INVALID_FIELD, 400)
    elif etype == "MFS_CASHOUT":
        _req_str(event, "agent_id")
        _req_str(event, "geo")
        _validate_memo(event)
    elif etype == "TRANSFER":
        if _req_str(event, "rail") not in _RAILS:
            raise ApiError(INVALID_FIELD, 400)
        _req_str(event, "device_id")
        _req_str(event, "geo")
        cp = _req_dict(event, "counterparty")
        _req_str(cp, "account_id")
        _req_str(cp, "bank")
        _req_str(cp, "name")
        if "first_seen" not in cp:
            raise ApiError(MISSING_FIELD, 400)
        fs = cp["first_seen"]
        if fs is not None:
            if not isinstance(fs, str) or not _DATE_RE.match(fs):
                raise ApiError(INVALID_FIELD, 400)
            try:
                date.fromisoformat(fs)
            except ValueError as exc:
                raise ApiError(INVALID_FIELD, 400) from exc
        _validate_memo(event)


def validate_accounts(event: dict[str, Any], ledger: Ledger) -> None:
    """Raise ApiError(400, UNKNOWN_ACCOUNT) if a money event references an unknown account."""
    etype = event["type"]
    if etype not in MONEY_TYPES:
        return
    if not ledger.has_account(event["account_id"]):
        raise ApiError(UNKNOWN_ACCOUNT, 400)
    if etype == "TRANSFER" and event["rail"] == "INTERNAL":
        if not ledger.has_account(event["counterparty"]["account_id"]):
            raise ApiError(UNKNOWN_ACCOUNT, 400)
