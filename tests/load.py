"""Load check (plan §11): 4 nights in parallel + bursts of 30 events;
assert p99 /decide latency is well under the 8 s budget.

Run: python tests/load.py
"""
from __future__ import annotations

PARALLEL_NIGHTS = 4
BURST_SIZE = 30
P99_BUDGET_S = 8.0
