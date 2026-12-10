"""Static schema checks -> 400 codes (plan §5), plus ApiError, the one error type
every module raises and app.py maps to {"error": "<CODE>"} (problem statement §8.4).

Order of checks: MALFORMED_JSON (in app.py) -> MISSING_FIELD -> INVALID_FIELD ->
UNKNOWN_TYPE -> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT. Invalid events are not stored
and never take a seq turn (plan §4.2).
"""
from __future__ import annotations

from typing import Any

MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
STALE_SEQ = "STALE_SEQ"
COMPILATION_FAILED = "COMPILATION_FAILED"


class ApiError(Exception):
    """Machine-readable failure: HTTP status + code. Raised by validate, session, compiler."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def validate_event(event: dict[str, Any]) -> None:
    """Raise ApiError(400) on the first schema violation; ignore unknown extra fields.

    Python bool is a subclass of int: every numeric check must reject bools (plan §1).
    """
    ...
