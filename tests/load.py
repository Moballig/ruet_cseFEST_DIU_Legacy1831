"""Load check (plan §11): 4 nights in parallel + bursts of 30 events;
assert p99 /decide latency is well under the 8 s budget.

Run: .venv/bin/python tests/load.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nightwatch.app import app, sequencer  # noqa: E402

PARALLEL_NIGHTS = 4
BURST_SIZE = 30
P99_BUDGET_S = 8.0


async def _run_night(client: httpx.AsyncClient, night_idx: int) -> list[float]:
    sid = f"LOAD-{night_idx}"
    latencies: list[float] = []

    start_ev = {
        "session_id": sid,
        "seq": 1,
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "type": "SESSION_START",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": f"A-{night_idx}", "customer_id": f"C-{night_idx}", "balance": 100000}],
            "rules": {
                "version": "R-LOAD",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-1",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is 50000 Taka or more, hold it for the analysts as an account takeover, and don't check any further rules.",
                    }
                ],
            },
        },
    }
    t0 = time.perf_counter()
    r = await client.post("/decide", json=start_ev)
    assert r.status_code == 200
    latencies.append(time.perf_counter() - t0)

    async def _send_tx(seq: int) -> float:
        ev = {
            "session_id": sid,
            "seq": seq,
            "ts": f"2026-12-10T22:{seq:02d}:00+06:00",
            "received_at": f"2026-12-10T22:{seq:02d}:01+06:00",
            "type": "TRANSFER",
            "customer": {
                "id": f"C-{night_idx}",
                "segment": "SALARIED",
                "age_band": "26-35",
                "account_age_days": 365,
                "last_active_days": 1,
                "avg_monthly_out": 20000,
                "home_geo": "Dhaka",
            },
            "account_id": f"A-{night_idx}",
            "amount": 5000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {
                "account_id": "X-1",
                "bank": "Test Bank",
                "name": "Vendor",
                "first_seen": None,
            },
        }
        s = time.perf_counter()
        resp = await client.post("/decide", json=ev)
        assert resp.status_code == 200
        return time.perf_counter() - s

    burst = await asyncio.gather(*(_send_tx(seq) for seq in range(2, BURST_SIZE + 2)))
    latencies.extend(burst)
    return latencies


async def main_async() -> int:
    sequencer.sessions.clear()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        per_night = await asyncio.gather(*(_run_night(client, i) for i in range(PARALLEL_NIGHTS)))
    all_lat = sorted(lat for lst in per_night for lat in lst)
    p99_idx = min(len(all_lat) - 1, int(0.99 * len(all_lat)))
    p99 = all_lat[p99_idx]
    print(f"Load test: {len(all_lat)} requests across {PARALLEL_NIGHTS} nights, p99={p99*1000:.2f} ms, max={all_lat[-1]*1000:.2f} ms")
    assert p99 < P99_BUDGET_S, f"p99 {p99:.3f}s exceeded {P99_BUDGET_S}s"
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
