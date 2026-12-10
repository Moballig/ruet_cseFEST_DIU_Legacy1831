# Night Watch — Implementation Plan
RUET CSE Fest 2K27 · Byte City AI Hackathon · Mission 01 (online preliminary)
Build window: 10 Dec 2026, 6:00–10:00 PM BST. Submissions lock at 10:00 PM. Service must stay up until 12 Dec, 10:00 PM.

---

## 0. Required skills (every agent, before writing any code)

- **REQUIRED:** load and follow `github.com/DietrichGebert/ponytail` for all planning and implementation work.
- **REQUIRED:** load and follow `github.com/nextlevelbuilder/ui-ux-pro-max-skill` for any UI surface (only the optional `/debug` status page below; no frontend is judged).
- Agents may add other skills where useful, but must not skip the two above.

---

## 1. Non-negotiables (read first)

- One deterministic answer per event; same night in → same responses out.
- Process every session strictly in `seq` order; never by `received_at`.
- **Run exactly one process / one worker.** All state is in memory; a second worker = split state = wrong balances.
- Every `/decide` answers within 8 s, including events held back for ordering or waiting on rule compilation.
- Duplicates (same seq, same payload) return the **first stored response byte-for-byte**, even after a rules change.
- Never add your own fraud logic. Enforce the rule text exactly, even when it looks wrong.
- Python `bool` is a subclass of `int`: every type check must treat booleans as non-numbers.

---

## 2. Stack & deployment

- Python 3.12, FastAPI, uvicorn (`--workers 1`), orjson, httpx (async LLM calls).
- Rule compiler: LLM via API (e.g. Anthropic `claude-sonnet-5-5`, temperature 0, JSON output), key in env var.
- Host: an always-on instance (Railway / Fly.io with auto-stop off / small VPS). Avoid hosts that sleep mid-evaluation and wipe memory.
- Deploy a skeleton (`/health` + ACK-everything `/decide`) in the first 20 minutes, then redeploy often.

---

## 3. Module map

```
nightwatch/
  app.py            FastAPI routes, JSON parse, error mapping
  validate.py       per-type schema checks -> 400 codes
  session.py        Session state + Sequencer (ordering, gap timeout, duplicates)
  pipeline.py       steps 1-7 of §10.2, verdict handling
  ledger.py         balances, reservations, holds, freezes, hold-capacity buckets
  history.py        processed-event log + indexes by customer/account/card/device/payee
  features.py       declarative feature registry (all f.* keywords)
  builtins.py       account.*, txn.*, counterparty.* facts
  rules/
    keywords.py     keyword table (single source of truth)
    compiler.py     English -> compiled rule (LLM + cache + double-compile check)
    schema.py       validates compiled rule shape/keywords/types
    engine.py       condition evaluation + ruleset evaluation
  respond.py        response builder + explanation string
tests/
  replay.py         replays Night_Watch_Night_0.json (waves, ooo order) and diffs every field
  scenarios/*.json  hand-written nights (see §11)
```

---

## 4. Request lifecycle & sequencer

Per-session state: `next_seq`, `stored[seq] -> (status, body, payload_hash)`, `given_up: set`, `waiting: {seq: Future}`, `asyncio.Lock`, compiled ruleset, ledger, history.

1. Parse body → `MALFORMED_JSON` if not a JSON object.
2. Static validation (§5) → 400 immediately. Invalid events are not stored and do not take a turn.
3. Unknown `session_id` (no SESSION_START) → `UNKNOWN_SESSION` (except SESSION_START itself).
4. `seq` already stored → same payload: return stored response; different payload → `409 PAYLOAD_MISMATCH`.
5. `seq < next_seq` and not stored (given up) → `409 STALE_SEQ`.
6. If RULES_UPDATE / SESSION_START: **start compiling now** (background task) so it overlaps the ordering wait.
7. Park the request until `seq == next_seq`, then process under the session lock, store, advance `next_seq`, wake the next waiter.
8. Gap timeout: when `next_seq` is missing and at least one later event is waiting, start a `gap_timeout_ms` timer (from when the first later event arrived). On expiry, add `next_seq` to `given_up`, advance, and repeat for the next head if it is also missing.

Payload comparison: canonical JSON hash of the whole event. Decision to confirm: exclude `received_at` from the hash or not (see §13).

---

## 5. Validation (400s)

| Code | Check |
|---|---|
| MALFORMED_JSON | not JSON, or not an object |
| MISSING_FIELD | required field absent or `null` (envelope + type fields + nested blocks); `memo` optional; `counterparty.first_seen` key required, `null` allowed |
| INVALID_FIELD | wrong type (bool is not int), `amount` ≤ 0 or non-integer, bad enum (rail, entry_mode, verdict, segment, age_band), `success` not bool, timestamp not `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$` or unparseable |
| UNKNOWN_TYPE | `type` not in the 15 event types |
| UNKNOWN_SESSION | no SESSION_START for this session |
| UNKNOWN_ACCOUNT | money event `account_id` not in `config.accounts`; INTERNAL transfer counterparty not in `config.accounts` |

Ignore unknown extra fields. Each invalid test event has exactly one problem, so check order matters little.

---

## 6. Pipeline & ledger

Money-in: SALARY_CREDIT, REMITTANCE_IN. Money-out: TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY. Everything else → plain ACK (`{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`), but still enters history.

1. Money-in → credit (even if frozen), `APPROVE ["NONE"]`, no rules.
2. Frozen → `DECLINE ["ACCOUNT_FROZEN"]`, `matched_rules: []`.
3. `available < amount` → `DECLINE ["INSUFFICIENT_FUNDS"]`.
4. Rule engine (§8) → decision, reason_codes, matched_rules, facts.
5. HOLD and bucket `(date, hour of ts in Dhaka)` already has `hold_capacity_per_hour` final holds → `APPROVE ["HOLD_CAPACITY_EXCEEDED"]`, matched_rules unchanged. Otherwise count it.
6. Final DECLINE and any matched DECLINE rule has `freeze: true` → `actions=[FREEZE]`, freeze account for the night.
7. Apply: APPROVE debits (INTERNAL also credits receiver now); HOLD reserves; DECLINE nothing. Set `balance_after` = available balance; store.

ANALYST_VERDICT (always ACK): if referenced stored decision is HOLD and still open → FRAUD releases reservation, LEGIT captures (INTERNAL: credit receiver). Mark resolved. FRAUD on any processed TRANSFER (whatever its decision) → add its `counterparty.account_id` to the confirmed-fraud set. Capacity never comes back.

---

## 7. Rule compiler (English → compiled rule)

- Compile each rule text independently and in parallel; cache globally by `sha256(text)` (identical text → identical rule across nights).
- Prompt contents: full keyword table, §1.7 conventions, outcome words, the P-03 example, and the traps below. Output exactly `{"when":…, "then":{"decision","reason","freeze"}, "stop":bool}`.
- Double-compile: run 2 calls in parallel; if canonical JSON differs, run a 3rd and take the majority.
- Validate with `rules/schema.py`: ops in set, values typed per op, decision/reason enums, freeze only on DECLINE, nesting ≤ 5. Invalid → retry once.
- Budget: hard timeout ~6 s for compile; on total failure answer `422 COMPILATION_FAILED` (SESSION_START → night runs on default; RULES_UPDATE → keep previous ruleset). Store the 422 for duplicates.

Traps to put in the prompt:
- Same meaning, different windows map to different keywords: failed logins 25 → `f.failed_25m`, 20/30/45/60 → `f.failed_logins_{N}m`; outgoing count 60 → `f.out_cnt_60m`, 10/15/20/25/30 → `f.out_count_{N}m`; card counts 5/10/15/30 → `card_cnt_5m` / `card_count_10m` / `card_txn_15m` / `card_30m`.
- Include-current vs not decides the keyword: `f.out_sum_30m` vs `f.out_sum_30m_inc`; `f.payers_60m` (excludes current) vs `f.senders_to_cp_60m` (includes current); `f.card_max_30m` vs `f.card_max_120m`.
- A window or concept the table doesn't define (e.g. failed logins in 50 minutes, a "risk score") → emit a non-table name like `undefined.failed_logins_50m`; it evaluates as missing. Never approximate.
- Named types: "the number 1" → integer `1` even against a boolean fact; "the string \"7000\"" → string. Booleans `true/false`, `null`.
- "X or more / at least" = gte, "X or less / no more than" = lte, "more than" = gt, "less than" = lt.
- "is not equal to" = `neq`; "it is not the case that …" = `not` over the whole group; "is missing or null" = `is_missing`.
- "contains any of these, ignoring case" = `contains_any`; empty lists/groups are said explicitly.
- Quoted values are copied exactly (case, spacing, Bangla).

---

## 8. Rule engine

- Enabled rules only, sorted by `(priority, id)` codepoint order. Evaluate in order; record every match; a matching stop rule ends evaluation.
- No match → `default.decision`, `[default.reason]`, `matched_rules: []`.
- Leaf semantics: any op except `is_missing` is **false** when fact is missing/null/wrong type (including `neq`, `not_in`); `not` then flips it.
- `eq/neq`: same JSON type required (bool ≠ int). `gt/gte/lt/lte`: fact and value ints, not bools. `in/not_in`: element must match type; empty `in` false, empty `not_in` true. `contains_any`: fact must be string; NFC + lower both sides; `""` element matches any present string; empty array false.
- `all([])` true, `any([])` false.
- Multiple matched rules → combination policy in §13 (isolate in one function).

---

## 9. Facts & features

`facts` = every built-in and `f.*` keyword read by any enabled rule of the live ruleset (regardless of stop), computed for this event; `null` if missing. Never echo `event.*` or undefined names. Only computed for events that reach step 4.

Built-ins (money-out only): `account.balance` (available before event), `txn.hour` (Dhaka), `txn.geo_is_home` (only events with geo), `txn.amount_pct_of_monthly_avg = amount*100 // max(1, avg)`. Transfer-only: `counterparty.is_new`, `counterparty.first_seen_days` (Dhaka calendar days), `counterparty.confirmed_fraud` (false if not flagged), `counterparty.mins_since_beneficiary_add` (latest BENEFICIARY_ADD of this customer for this payee).

Feature registry: one declarative spec per keyword:
`{kind: count|distinct|sum|max|last_field|mins_since, types, key, filter, window_min, include_current, empty: 0|missing}`

- History = valid, non-duplicate, processed events in seq order, any decision; excludes given-up and invalid events.
- Key: past event counts only if its key value equals the current event's; current event lacks the key → feature missing.
- Window: `ts ∈ [t−W, t]` inclusive. "Since" = floor of whole minutes.
- `include_current` counts the current event only if it matches type + filter.
- Features see history from before the RULES_UPDATE that first reads them.

---

## 10. Response

- Money events: `decision, reason_codes, matched_rules, actions, balance_after, facts, explanation` (explanation like `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, …"`).
- Steps 2/3 responses: `matched_rules: []`, `actions: []`, facts `{}`.
- Non-money: plain ACK. SESSION_START / RULES_UPDATE success: plain ACK.

---

## 11. Testing (no grader during contest)

- `tests/replay.py`: replay Night 0 exactly (wave `seq` sequential; `ooo` order [4,3] concurrently, ≤100 ms stagger); diff status + every graded field. Must be 100% green.
- Write scenario nights for: duplicate after RULES_UPDATE, payload mismatch, dropped seq → gap timeout → late copy → STALE_SEQ, two consecutive drops, 30 concurrent withdrawals on one account (no overdraft), hold capacity per hour, INTERNAL approve vs held + LEGIT, FRAUD verdict → confirmed_fraud, freeze then money-in still credits, every 400 code, a 422 path, boolean-vs-number rule, `not` over missing fact.
- Compiler unit test: compile the R-1 and R-2 texts and compare with the §1.7 JSON exactly; add paraphrased variants.
- Load: 4 nights in parallel + bursts of 30; check p99 latency well under 8 s.

---

## 12. Build order (time-boxed)

1. Skeleton + deploy (`/health`, ACK stub) — 20 min.
2. Validation + sequencer + duplicates/stale/mismatch — 40 min.
3. Ledger + pipeline + verdicts + freeze + capacity — 40 min.
4. Feature registry + built-ins — 40 min.
5. Compiler (LLM, cache, schema check) + engine — 50 min.
6. Night 0 replay green + scenario tests + redeploy — 30 min.
7. README, explanation video, submit by 9:45 PM — 20 min.

---

## 13. Open ambiguities (decide, log in README, keep isolated)

- **Multiple matched rules:** assumed final decision = most severe (DECLINE > HOLD > APPROVE); reason_codes = matched rules' reasons in evaluation order, de-duplicated. Check the Participant Guidelines / organizers.
- **Duplicate payload hash:** include or exclude `received_at`. Default: exclude.
- **Gap timer start:** assumed from arrival of the first later waiting event.

---

## 14. Submission checklist

- Public HTTPS base URL, `/health` → `{"status":"ok"}`.
- GitHub repo (public or shared with organizers), README with run/deploy steps and the §13 decisions.
- Explanation video (tie-breaker only).
- Instance set to always-on, single worker, LLM key in env, budget/rate limits sufficient for 48 h.
