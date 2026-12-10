"""Session state + Sequencer: ordering, gap timeout, duplicates (plan §4).

Per-session: next_seq, stored[seq] -> (status, body, payload_hash), given_up,
waiting {seq: Future}, asyncio.Lock, compiled ruleset, ledger, history.
Processing is strictly seq order, never received_at; exactly one worker (plan §1).
RULES_UPDATE / SESSION_START start rule compilation in the background so it
overlaps the ordering wait (plan §4.6).
"""
from __future__ import annotations

import asyncio
from typing import Any

from nightwatch.history import History
from nightwatch.ledger import Ledger
from nightwatch.pipeline import run as run_pipeline
from nightwatch.rules.compiler import compile_ruleset
from nightwatch.rules.engine import RuleSet
from nightwatch.validate import ApiError


class Session:
    """In-memory state for one session_id; created by SESSION_START."""

    next_seq: int
    stored: dict[int, tuple[str, dict[str, Any], str]]
    given_up: set[int]
    waiting: dict[int, asyncio.Future]
    lock: asyncio.Lock
    ruleset: RuleSet
    ledger: Ledger
    history: History


class Sequencer:
    """Parks each request until seq == next_seq, then processes under the session lock."""

    def __init__(self) -> None: ...

    async def submit(self, event: dict[str, Any]) -> dict[str, Any]:
        """Full plan §4 lifecycle: parse-order, duplicates, stale, park, gap timer, store."""
        ...

    def _start_gap_timer(self, session: Session) -> None:
        """gap_timeout_ms from arrival of the first later waiting event (plan §13)."""
        ...

    def _give_up_missing(self, session: Session) -> None:
        """On expiry: mark next_seq given up, advance, repeat for the next missing head."""
        ...
