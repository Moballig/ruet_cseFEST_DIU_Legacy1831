# Night Watch — project context

Read this first, then the plan. Everything here links out; nothing is duplicated.

- **Source of truth:** [Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md](Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md) — before coding also read its §15 (ranked failure modes) and §16 (graded edge-case checklist = acceptance criteria).
- **Problem statement / rule language:** `problem_set/*.pdf`
- **Fixture:** [problem_set/Night_Watch_Night_0.json](problem_set/Night_Watch_Night_0.json) (night P-03: 7 deliveries, `ooo` wave `[4,3]`)
- **Agent entry points:** [claude.md](claude.md) · [agent.md](agent.md)

## What

One HTTPS service, two endpoints — `GET /health` → `{"status":"ok"}`, `POST /decide` → one
deterministic response per event (plan §2). Contest window 10 Dec 2026 6–10 PM BST;
service must stay up until 12 Dec 10 PM. Skeleton status: **files linked, no logic yet** (build order: plan §12).

## Invariants (plan §1 — never trade these away)

1. One deterministic answer per event; same night in → same responses out.
2. Strict `seq` order, never `received_at`.
3. Exactly one process / one worker — all state is memory (second worker = split state).
4. Every `/decide` answered within 8 s, including parked events.
5. Duplicates (same seq, same payload) return the first stored response byte-for-byte, even after a rules change.
6. No fraud logic of your own — enforce rule text exactly, even when it looks wrong.
7. Python `bool` is a subclass of `int` — every type check must reject bools.

## File map (plan §3 — each file links to what it depends on)

| File | Owns | Imports |
|---|---|---|
| [nightwatch/app.py](nightwatch/app.py) | routes, JSON parse, error mapping → `{"error": CODE}` | validate, session, respond |
| [nightwatch/validate.py](nightwatch/validate.py) | 400 codes + `ApiError` (also used for 409/422) | — |
| [nightwatch/session.py](nightwatch/session.py) | `Session`, `Sequencer`: ordering, gap timeout, duplicates | pipeline, ledger, history, rules.compiler, rules.engine, validate |
| [nightwatch/pipeline.py](nightwatch/pipeline.py) | steps 1–7 (plan §6), ANALYST_VERDICT | builtins, features, ledger, history, respond, rules.engine |
| [nightwatch/ledger.py](nightwatch/ledger.py) | balances, reservations, freezes, hold-capacity buckets | — |
| [nightwatch/history.py](nightwatch/history.py) | processed-event log + customer/account/card/device/payee indexes | — |
| [nightwatch/features.py](nightwatch/features.py) | `FeatureSpec` registry, all `f.*` keywords (plan §9) | history |
| [nightwatch/builtins.py](nightwatch/builtins.py) | `account.*`, `txn.*`, `counterparty.*` facts | ledger, history |
| [nightwatch/respond.py](nightwatch/respond.py) | response bodies + explanation string (plan §10) | — |
| [nightwatch/rules/keywords.py](nightwatch/rules/keywords.py) | keyword table, single source of truth (plan §7) | — |
| [nightwatch/rules/compiler.py](nightwatch/rules/compiler.py) | English → compiled rule: LLM, cache, double-compile | rules.keywords, rules.schema |
| [nightwatch/rules/schema.py](nightwatch/rules/schema.py) | compiled-rule shape/type/enum checks | rules.keywords |
| [nightwatch/rules/engine.py](nightwatch/rules/engine.py) | condition + ruleset evaluation, `combine()` = §13 policy | — |
| [tests/replay.py](tests/replay.py) | Night 0 + scenario replay, field-by-field diff | nightwatch.app |
| [tests/test_compiler.py](tests/test_compiler.py) | R-1/R-2 compile == §1.7 reference | — |
| [tests/load.py](tests/load.py) | 4 parallel nights + bursts, p99 < 8 s | — |

## Scenarios (plan §11 → `tests/scenarios/`)

`duplicate_after_rules_update` · `payload_mismatch` · `dropped_seq_gap_timeout` (late copy → STALE_SEQ) ·
`two_consecutive_drops` · `concurrent_withdrawals` (30 on one account, no overdraft) ·
`hold_capacity_per_hour` · `internal_hold_legit` (INTERNAL approve vs held + LEGIT) ·
`fraud_verdict` (→ confirmed_fraud) · `freeze_money_in` (money-in still credits) ·
`invalid_400_codes` (every 400 code) · `compilation_failed_422` · `boolean_vs_number_rule` ·
`not_over_missing_fact`. All stubs — fill deliveries + expected `status`/`body` during build step 6.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn nightwatch.app:app --workers 1   # single worker, always
.venv/bin/python tests/replay.py
.venv/bin/pytest tests/test_compiler.py
```

## Open decisions (plan §13, tracked in [README.md](README.md))

Multiple-match combination · `received_at` in duplicate hash (default: exclude) · gap-timer start
(default: first later waiting event). Keep each isolated in one function, log the choice in README.
