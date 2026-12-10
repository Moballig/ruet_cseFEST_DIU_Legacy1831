"""Session state + Sequencer: ordering, gap timeout, duplicates (plan §4).

Per-session: next_seq, stored[seq] -> (status, body, payload_hash), given_up,
waiting {seq: (Future, payload_hash)}, asyncio.Lock, compiled ruleset, ledger, history.
Processing is strictly seq order, never received_at; exactly one worker (plan §1).
RULES_UPDATE / SESSION_START start rule compilation in the background so it
overlaps the ordering wait (plan §4.6).
"""
from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import orjson

from nightwatch.history import History
from nightwatch.ledger import Ledger
from nightwatch.pipeline import run as run_pipeline
from nightwatch.respond import ack, error
from nightwatch.rules.compiler import compile_ruleset
from nightwatch.rules.engine import RuleSet
from nightwatch.validate import (
    COMPILATION_FAILED,
    PAYLOAD_MISMATCH,
    STALE_SEQ,
    UNKNOWN_SESSION,
    ApiError,
    validate_accounts,
)


def _payload_hash(event: dict[str, Any]) -> str:
    """Canonical hash excluding received_at (plan §13 default)."""
    canonical = {k: v for k, v in event.items() if k != "received_at"}
    raw = orjson.dumps(canonical, option=orjson.OPT_SORT_KEYS)
    return hashlib.sha256(raw).hexdigest()


class Session:
    """In-memory state for one session_id; created by SESSION_START."""

    def __init__(
        self,
        *,
        ledger: Ledger,
        ruleset: RuleSet,
        hold_capacity_per_hour: int,
        gap_timeout_ms: int,
    ) -> None:
        self.next_seq: int = 1
        self.stored: dict[int, tuple[int, dict[str, Any], str]] = {}
        self.given_up: set[int] = set()
        self.waiting: dict[int, tuple[asyncio.Future[None], str]] = {}
        self.lock: asyncio.Lock = asyncio.Lock()
        self.ruleset: RuleSet = ruleset
        self.ledger: Ledger = ledger
        self.history: History = History()
        self.hold_capacity_per_hour: int = hold_capacity_per_hour
        self.gap_timeout_ms: int = gap_timeout_ms
        self.gap_timer: asyncio.TimerHandle | None = None


class Sequencer:
    """Parks each request until seq == next_seq, then processes under the session lock."""

    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}

    async def submit(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Full plan §4 lifecycle: duplicates, stale, park, gap timer, store."""
        session_id = event["session_id"]
        seq = event["seq"]
        etype = event["type"]
        p_hash = _payload_hash(event)

        if etype == "SESSION_START" and session_id not in self.sessions:
            return await self._handle_session_start(event, p_hash)

        session = self.sessions.get(session_id)
        if session is None:
            raise ApiError(UNKNOWN_SESSION, 400)

        validate_accounts(event, session.ledger)

        # Duplicate / stale check before parking
        if seq in session.stored:
            st, body, s_hash = session.stored[seq]
            if s_hash != p_hash:
                raise ApiError(PAYLOAD_MISMATCH, 409)
            return st, body

        if seq in session.given_up or seq < session.next_seq:
            # Check stored one more time in case it just finished
            if seq in session.stored:
                st, body, s_hash = session.stored[seq]
                if s_hash != p_hash:
                    raise ApiError(PAYLOAD_MISMATCH, 409)
                return st, body
            raise ApiError(STALE_SEQ, 409)

        # Start RULES_UPDATE compilation immediately so it overlaps any ordering wait.
        compile_task: asyncio.Task[RuleSet] | None = None
        if etype == "RULES_UPDATE":
            rules_obj = event["rules"]
            compile_task = asyncio.create_task(
                compile_ruleset(
                    rules_obj["version"],
                    rules_obj["rules"],
                    default=rules_obj["default"],
                )
            )

        # Duplicate arrival while same seq is already parked waiting
        if seq in session.waiting:
            fut, w_hash = session.waiting[seq]
            if w_hash != p_hash:
                if compile_task:
                    compile_task.cancel()
                raise ApiError(PAYLOAD_MISMATCH, 409)
            await asyncio.shield(fut)
            st, body, _ = session.stored[seq]
            return st, body

        # Park until seq == session.next_seq
        if seq > session.next_seq:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[None] = loop.create_future()
            session.waiting[seq] = (fut, p_hash)
            if session.gap_timer is None:
                self._start_gap_timer(session)
            await fut

        async with session.lock:
            # Re-check stored/stale after acquiring lock
            if seq in session.stored:
                st, body, s_hash = session.stored[seq]
                if compile_task:
                    compile_task.cancel()
                if s_hash != p_hash:
                    raise ApiError(PAYLOAD_MISMATCH, 409)
                return st, body

            if seq in session.given_up or seq < session.next_seq:
                if compile_task:
                    compile_task.cancel()
                raise ApiError(STALE_SEQ, 409)

            self._cancel_gap_timer(session)

            if etype == "RULES_UPDATE":
                assert compile_task is not None
                try:
                    compiled = await compile_task
                    session.ruleset = compiled
                    session.history.append(event, decision="ACK")
                    status, body = 200, ack()
                except ApiError as exc:
                    status, body = exc.status, error(exc.code)
            else:
                body = run_pipeline(
                    event,
                    ledger=session.ledger,
                    history=session.history,
                    ruleset=session.ruleset,
                    hold_capacity_per_hour=session.hold_capacity_per_hour,
                )
                status = 200

            session.stored[seq] = (status, body, p_hash)
            session.next_seq = seq + 1
            self._wake_or_arm(session)
            return status, body

    async def _handle_session_start(
        self, event: dict[str, Any], p_hash: str
    ) -> tuple[int, dict[str, Any]]:
        cfg = event["config"]
        rules_obj = cfg["rules"]
        fallback_ruleset: RuleSet = {
            "version": rules_obj["version"],
            "default": rules_obj["default"],
            "rules": [],
        }
        session = Session(
            ledger=Ledger(cfg["accounts"]),
            ruleset=fallback_ruleset,
            hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
            gap_timeout_ms=cfg["gap_timeout_ms"],
        )
        # Register immediately so duplicate/concurrent calls see the session
        self.sessions[event["session_id"]] = session
        async with session.lock:
            try:
                session.ruleset = await compile_ruleset(
                    rules_obj["version"],
                    rules_obj["rules"],
                    default=rules_obj["default"],
                )
                status, body = 200, ack()
            except ApiError as exc:
                # Rule Language §1.8: night exists with default rules; 422 stored under seq 1
                status, body = exc.status, error(exc.code)
            session.stored[1] = (status, body, p_hash)
            session.next_seq = 2
            self._wake_or_arm(session)
            return status, body

    def _cancel_gap_timer(self, session: Session) -> None:
        if session.gap_timer is not None:
            session.gap_timer.cancel()
            session.gap_timer = None

    def _start_gap_timer(self, session: Session) -> None:
        """gap_timeout_ms from arrival of the first later waiting event (plan §13)."""
        self._cancel_gap_timer(session)
        loop = asyncio.get_running_loop()
        delay = session.gap_timeout_ms / 1000.0
        session.gap_timer = loop.call_later(
            delay, lambda: asyncio.create_task(self._give_up_missing(session))
        )

    def _wake_or_arm(self, session: Session) -> None:
        if session.next_seq in session.waiting:
            fut, _ = session.waiting.pop(session.next_seq)
            if not fut.done():
                fut.set_result(None)
        elif session.waiting and session.gap_timer is None:
            self._start_gap_timer(session)

    async def _give_up_missing(self, session: Session) -> None:
        """On expiry: mark next_seq given up, advance, repeat for the next missing head."""
        async with session.lock:
            session.gap_timer = None
            while session.waiting and session.next_seq not in session.waiting:
                session.given_up.add(session.next_seq)
                session.next_seq += 1
            self._wake_or_arm(session)
