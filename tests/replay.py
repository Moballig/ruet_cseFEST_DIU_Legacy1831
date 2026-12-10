"""Replay Night 0 and diff every graded field (plan §11).

Drives the app in-process (ASGI) in wave order: sequential seq for normal waves,
concurrent <=100 ms stagger for `ooo` waves (Night 0: order [4, 3]).
Must be 100% green before touching anything else.

Scenario nights in tests/scenarios/ (plan §11), one file per bullet:
  duplicate_after_rules_update  payload_mismatch      dropped_seq_gap_timeout
  two_consecutive_drops        concurrent_withdrawals hold_capacity_per_hour
  internal_hold_legit          fraud_verdict          freeze_money_in
  invalid_400_codes            compilation_failed_422 boolean_vs_number_rule
  not_over_missing_fact

Run: python tests/replay.py [night.json ...]
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nightwatch.app import app

ROOT = Path(__file__).resolve().parent.parent
NIGHT_0 = ROOT / "problem_set" / "Night_Watch_Night_0.json"
SCENARIOS = Path(__file__).resolve().parent / "scenarios"


def load_night(path: Path) -> dict[str, Any]:
    """Read one night file (waves + deliveries with expected status/body)."""
    ...


def replay(night: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Send every delivery in wave order; -> [(label, expected, actual), ...]."""
    ...


def diff(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Every mismatched field path, status first, then each graded body field."""
    ...


def main() -> int:
    """Replay Night 0 then all scenarios; print diffs; exit non-zero on any mismatch."""
    ...
