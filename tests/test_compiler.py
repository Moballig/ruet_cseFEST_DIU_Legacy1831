"""Compiler unit tests (plan §11): compile R-1 and R-2 texts and compare with
the Rule Language §1.7 reference JSON exactly, plus paraphrased and edge-case variants.

Run: .venv/bin/pytest tests/test_compiler.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nightwatch.rules.compiler import compile_ruleset  # noqa: E402
from nightwatch.rules.engine import eval_condition, evaluate  # noqa: E402

NIGHT_0 = ROOT / "problem_set" / "Night_Watch_Night_0.json"

REFERENCE_R1: list[dict] = [
    {
        "id": "R-ATO-02",
        "priority": 10,
        "enabled": True,
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    }
]

REFERENCE_R2: list[dict] = [
    {
        "id": "R-ATO-02",
        "priority": 10,
        "enabled": True,
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    },
    {
        "id": "R-ATO-03",
        "priority": 20,
        "enabled": True,
        "when": {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        },
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
        "stop": False,
    },
]


def test_r1_and_r2_match_reference() -> None:
    night0 = json.loads(NIGHT_0.read_text(encoding="utf-8"))
    r1_raw = night0["deliveries"][0]["event"]["config"]["rules"]
    r2_raw = night0["deliveries"][4]["event"]["rules"]

    c1 = asyncio.run(compile_ruleset(r1_raw["version"], r1_raw["rules"], default=r1_raw["default"]))
    c2 = asyncio.run(compile_ruleset(r2_raw["version"], r2_raw["rules"], default=r2_raw["default"]))

    assert c1["rules"] == REFERENCE_R1
    assert c2["rules"] == REFERENCE_R2


def test_paraphrased_and_edge_rules() -> None:
    rules = [
        {
            "id": "R-BOOL-NUM",
            "priority": 10,
            "enabled": True,
            "text": "If whether the payee is new equals the number 1, decline it as mule activity, and keep checking the rest.",
        },
        {
            "id": "R-NOT-MISSING",
            "priority": 20,
            "enabled": True,
            "text": "If it is not the case that the memo contains any of these, ignoring case: \"loan\", \"urgent\", hold it for the analysts as a social engineering scam, and keep checking the rest.",
        },
        {
            "id": "R-UNDEF",
            "priority": 30,
            "enabled": True,
            "text": "If the customer has failed to log in 3 or more times in the 50 minutes before this event, hold it for the analysts as an account takeover, and don't check any further rules.",
        },
        {
            "id": "R-BOTH-NONE",
            "priority": 40,
            "enabled": True,
            "text": "If both the amount is at least 1000 Taka and the event type is none of these: \"CARD_TXN\", approve it with no fraud reason, and keep checking the rest.",
        },
    ]
    compiled = asyncio.run(compile_ruleset("R-TEST", rules, default={"decision": "APPROVE", "reason": "NONE"}))
    r_bool, r_not, r_undef, r_both = compiled["rules"]

    assert r_bool["when"] == {"fact": "counterparty.is_new", "op": "eq", "value": 1}
    assert eval_condition(r_bool["when"], {"counterparty.is_new": True}) is False

    assert r_not["when"] == {
        "not": {"fact": "event.memo", "op": "contains_any", "value": ["loan", "urgent"]}
    }
    assert eval_condition(r_not["when"], {}) is True

    assert r_undef["when"]["fact"].startswith("undefined.")
    assert eval_condition(r_undef["when"], {"f.failed_logins_45m": 10}) is False

    assert r_both["when"] == {
        "all": [
            {"fact": "event.amount", "op": "gte", "value": 1000},
            {"fact": "event.type", "op": "not_in", "value": ["CARD_TXN"]},
        ]
    }
    # Combined evaluation: R-NOT-MISSING (HOLD, SOCIAL_ENGINEERING_SCAM) + R-BOTH-NONE (APPROVE, NONE)
    res = evaluate(compiled, {"event.amount": 2000, "event.type": "TRANSFER", "counterparty.is_new": True})
    assert res["decision"] == "HOLD"
    assert res["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM"]
    assert res["matched_rules"] == ["R-NOT-MISSING", "R-BOTH-NONE"]
