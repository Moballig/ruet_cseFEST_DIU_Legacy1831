"""Pipeline steps 1-7 (plan §6, Problem Statement §10.2) + ANALYST_VERDICT handling.

1 money-in -> credit+APPROVE | 2 frozen -> DECLINE | 3 available < amount ->
4 rule engine -> 5 hold capacity -> 6 freeze on matched DECLINE with freeze:true ->
7 apply and set balance_after. Steps 2/3 answer with empty matched_rules/actions/facts.
Never adds fraud logic of its own: the rule text is enforced exactly (plan §1).
"""
from __future__ import annotations

from typing import Any

from nightwatch.builtins import compute as compute_builtins
from nightwatch.features import FEATURES, compute_all as compute_features
from nightwatch.history import History
from nightwatch.ledger import Ledger
from nightwatch.respond import ack, money_response
from nightwatch.rules.engine import RuleSet, evaluate
from nightwatch.rules.keywords import GRADED_FACT_NAMES

MONEY_IN: frozenset[str] = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT: frozenset[str] = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def _collect_facts_from_node(node: dict[str, Any], out: list[str]) -> None:
    if "all" in node:
        for c in node["all"]:
            _collect_facts_from_node(c, out)
    elif "any" in node:
        for c in node["any"]:
            _collect_facts_from_node(c, out)
    elif "not" in node:
        _collect_facts_from_node(node["not"], out)
    else:
        f = node.get("fact")
        if isinstance(f, str) and f in GRADED_FACT_NAMES and f not in out:
            out.append(f)


def extract_ruleset_fact_names(ruleset: RuleSet) -> list[str]:
    """Ordered unique built-in and f.* fact names read by enabled rules."""
    names: list[str] = []
    for rule in ruleset.get("rules", []):
        if rule.get("enabled", True):
            _collect_facts_from_node(rule["when"], names)
    return names


def _flatten_event_fields(event: dict[str, Any], prefix: str = "event") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in event.items():
        path = f"{prefix}.{k}"
        if isinstance(v, dict):
            out.update(_flatten_event_fields(v, path))
        elif v is not None and not isinstance(v, list):
            out[path] = v
    return out


def hold_bucket_full(ledger: Ledger, ts: str, capacity: int) -> bool:
    """Hourly hold-capacity check (Dhaka hour, session-wide); counted only on final HOLD."""
    return ledger.hold_hour_full(ts, capacity)


def apply_verdict(event: dict[str, Any], *, ledger: Ledger, history: History) -> dict[str, Any]:
    """ANALYST_VERDICT (always ACK): release/capture open holds, mark confirmed fraud (plan §6)."""
    ref_seq = event["ref_seq"]
    verdict = event["verdict"]
    rec = history.get_by_seq(ref_seq)
    if rec is not None:
        if rec["decision"] == "HOLD":
            if verdict == "FRAUD":
                ledger.release(ref_seq)
            elif verdict == "LEGIT":
                ledger.capture(ref_seq)
        if verdict == "FRAUD" and rec["event"].get("type") == "TRANSFER":
            history.mark_confirmed_fraud(rec["event"]["counterparty"]["account_id"])
    return ack()


def run(
    event: dict[str, Any],
    *,
    ledger: Ledger,
    history: History,
    ruleset: RuleSet,
    hold_capacity_per_hour: int = 0,
) -> dict[str, Any]:
    """One event through steps 1-7; non-money events get plain ACK and enter history."""
    etype = event["type"]

    if etype not in MONEY_IN and etype not in MONEY_OUT:
        if etype == "ANALYST_VERDICT":
            apply_verdict(event, ledger=ledger, history=history)
        history.append(event, decision="ACK")
        return ack()

    acct = event["account_id"]
    amt = event["amount"]

    # Step 1: Money coming in
    if etype in MONEY_IN:
        ledger.credit(acct, amt)
        history.append(event, decision="APPROVE")
        bal = ledger.available(acct)
        assert bal is not None
        return money_response(
            decision="APPROVE",
            reason_codes=["NONE"],
            matched_rules=[],
            actions=[],
            balance_after=bal,
            facts={},
        )

    # Step 2: Frozen account
    if ledger.is_frozen(acct):
        history.append(event, decision="DECLINE")
        bal = ledger.available(acct)
        assert bal is not None
        return money_response(
            decision="DECLINE",
            reason_codes=["ACCOUNT_FROZEN"],
            matched_rules=[],
            actions=[],
            balance_after=bal,
            facts={},
        )

    # Step 3: Insufficient funds
    avail = ledger.available(acct)
    assert avail is not None
    if avail < amt:
        history.append(event, decision="DECLINE")
        return money_response(
            decision="DECLINE",
            reason_codes=["INSUFFICIENT_FUNDS"],
            matched_rules=[],
            actions=[],
            balance_after=avail,
            facts={},
        )

    # Step 4: Rule engine
    wanted_names = extract_ruleset_fact_names(ruleset)
    builtin_vals = compute_builtins(event, ledger=ledger, history=history)
    feature_names = {n for n in wanted_names if n in FEATURES}
    feature_vals = compute_features(feature_names, event, history)

    graded_facts: dict[str, Any] = {}
    for name in wanted_names:
        if name in feature_vals:
            graded_facts[name] = feature_vals[name]
        else:
            graded_facts[name] = builtin_vals.get(name, None)

    eval_facts = {**_flatten_event_fields(event), **graded_facts}
    res = evaluate(ruleset, eval_facts)
    decision: str = res["decision"]
    reason_codes: list[str] = res["reason_codes"]
    matched_rules: list[str] = res["matched_rules"]
    freeze: bool = res["freeze"]

    # Step 5: Hold capacity
    if decision == "HOLD":
        if hold_bucket_full(ledger, event["ts"], hold_capacity_per_hour):
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            ledger.count_hold(event["ts"])

    # Step 6: Freeze
    if decision == "DECLINE" and freeze:
        actions: list[dict[str, Any]] = [{"type": "FREEZE", "account_id": acct}]
        ledger.freeze(acct)
    else:
        actions = []

    # Step 7: Apply and store
    if decision == "APPROVE":
        ledger.debit(acct, amt)
        if etype == "TRANSFER" and event["rail"] == "INTERNAL":
            ledger.credit(event["counterparty"]["account_id"], amt)
    elif decision == "HOLD":
        recv = (
            event["counterparty"]["account_id"]
            if (etype == "TRANSFER" and event["rail"] == "INTERNAL")
            else None
        )
        ledger.reserve(acct, amt, event["seq"], receiver_id=recv)

    history.append(event, decision=decision)
    bal_after = ledger.available(acct)
    assert bal_after is not None
    return money_response(
        decision=decision,
        reason_codes=reason_codes,
        matched_rules=matched_rules,
        actions=actions,
        balance_after=bal_after,
        facts=graded_facts,
    )
