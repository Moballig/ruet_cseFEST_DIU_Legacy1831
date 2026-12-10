"""Replay Night 0 and scenarios, diffing every graded field (plan §11).

Drives the app in-process (ASGI) in wave order: sequential seq for normal waves,
concurrent <=100 ms stagger for `ooo` / `burst` waves (Night 0: order [4, 3]).

Run: .venv/bin/python tests/replay.py [night.json ...]
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nightwatch.app import app, sequencer  # noqa: E402

NIGHT_0 = ROOT / "problem_set" / "Night_Watch_Night_0.json"
SCENARIOS = Path(__file__).resolve().parent / "scenarios"


def load_night(path: Path) -> dict[str, Any]:
    """Read one night file (waves + deliveries with expected status/body)."""
    return json.loads(path.read_text(encoding="utf-8"))


async def _send_one(
    client: httpx.AsyncClient, delivery: dict[str, Any], delay_s: float = 0.0
) -> dict[str, Any]:
    if delay_s > 0:
        await asyncio.sleep(delay_s)
    if "raw_body" in delivery:
        raw = delivery["raw_body"]
        content = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
        resp = await client.post("/decide", content=content, headers={"content-type": "application/json"})
    else:
        resp = await client.post("/decide", json=delivery["event"])
    return {"status": resp.status_code, "body": resp.json()}


async def _replay_async(night: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    deliveries = night.get("deliveries", [])
    waves = night.get("waves", [])
    results: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            wave_kind = d.get("wave", "seq")
            if wave_kind in ("ooo", "burst"):
                block_id = d.get("block", 0)
                group: list[dict[str, Any]] = []
                while (
                    i < len(deliveries)
                    and deliveries[i].get("wave") == wave_kind
                    and deliveries[i].get("block", 0) == block_id
                ):
                    group.append(deliveries[i])
                    i += 1

                wave_cfg = waves[block_id] if block_id < len(waves) else {}
                order = wave_cfg.get("order")
                if order:
                    by_seq = {g["event"]["seq"]: g for g in group}
                    ordered = [by_seq[s] for s in order if s in by_seq]
                else:
                    ordered = group

                stagger_s = wave_cfg.get("stagger_ms", 20 if wave_kind == "ooo" else 0) / 1000.0
                tasks = [
                    asyncio.create_task(
                        _send_one(client, item, delay_s=idx * stagger_s + item.get("delay_ms", 0) / 1000.0)
                    )
                    for idx, item in enumerate(ordered)
                ]
                actuals = await asyncio.gather(*tasks)
                for item, actual in zip(ordered, actuals):
                    seq = item.get("event", {}).get("seq", "?")
                    label = f"{night.get('night', '?')}#seq={seq}"
                    results.append((label, {"status": item["status"], "body": item["body"]}, actual))
            else:
                delay_s = d.get("delay_ms", 0) / 1000.0
                actual = await _send_one(client, d, delay_s=delay_s)
                seq = d.get("event", {}).get("seq", "?") if isinstance(d.get("event"), dict) else "?"
                label = f"{night.get('night', '?')}#seq={seq}"
                results.append((label, {"status": d["status"], "body": d["body"]}, actual))
                i += 1
    return results


def replay(night: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Send every delivery in wave order; -> [(label, expected, actual), ...]."""
    sequencer.sessions.clear()
    return asyncio.run(_replay_async(night))


def diff(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Every mismatched field path, status first, then each graded body field."""
    errs: list[str] = []
    if expected["status"] != actual["status"]:
        errs.append(f"status: expected {expected['status']} got {actual['status']} ({actual['body']})")
        return errs

    eb = expected["body"]
    ab = actual["body"]
    if expected["status"] != 200:
        if eb.get("error") != ab.get("error"):
            errs.append(f"error: expected {eb.get('error')!r} got {ab.get('error')!r}")
        return errs

    for key in ("decision", "reason_codes", "matched_rules", "actions"):
        if eb.get(key) != ab.get(key):
            errs.append(f"{key}: expected {eb.get(key)!r} got {ab.get(key)!r}")

    if "balance_after" in eb:
        if eb["balance_after"] != ab.get("balance_after"):
            errs.append(f"balance_after: expected {eb['balance_after']!r} got {ab.get('balance_after')!r}")
        if not isinstance(ab.get("explanation"), str) or not ab.get("explanation"):
            errs.append("explanation: missing or empty on money event")

    if "facts" in eb:
        af = ab.get("facts")
        if af != eb["facts"]:
            errs.append(f"facts: expected {eb['facts']!r} got {af!r}")

    return errs


def main(argv: list[str] | None = None) -> int:
    """Replay Night 0 then all scenarios; print diffs; exit non-zero on any mismatch."""
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(a) for a in args] if args else [NIGHT_0, *sorted(SCENARIOS.glob("*.json"))]

    failures = 0
    total_deliveries = 0
    for path in paths:
        night = load_night(path)
        if not night.get("deliveries"):
            print(f"SKIP {path.name}: no deliveries")
            continue
        outcomes = replay(night)
        night_errs = 0
        for label, exp, act in outcomes:
            total_deliveries += 1
            mismatches = diff(exp, act)
            if mismatches:
                night_errs += 1
                failures += 1
                print(f"FAIL {label}: " + "; ".join(mismatches))
        if night_errs == 0:
            print(f"PASS {path.name} ({len(outcomes)} deliveries)")
    print(f"Summary: {total_deliveries - failures}/{total_deliveries} deliveries passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
