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
- **Next: §15 (ranked failure modes) and §16 (complete graded edge-case checklist)** — the acceptance criteria; a top-10 finish needs near-perfect correctness there. Ties go to Taka saved, then the video, and Taka only comes from exact rule enforcement.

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
- **§16 is the test matrix:** every checklist bullet must be covered by a replay assertion, a scenario night, or a unit test.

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

- **Multiple matched rules:** assumed final decision = most severe (DECLINE > HOLD > APPROVE); reason_codes = matched rules' reasons in evaluation order, de-duplicated. **Unconfirmed — ask the organizers with the question below; do not guess (§15.6).**
- **Duplicate reason codes and NONE handling:** unconfirmed (§16 Rule engine). Ask together with the multi-match question.
- **Duplicate payload hash:** include or exclude `received_at`. Default: exclude.
- **Gap timer start:** assumed from arrival of the first later waiting event.

---

## 14. Submission checklist

- Public HTTPS base URL, `/health` → `{"status":"ok"}`.
- GitHub repo (public or shared with organizers), README with run/deploy steps and the §13 decisions.
- Explanation video (tie-breaker only).
- Instance set to always-on, single worker, LLM key in env, budget/rate limits sufficient for 48 h.
- No commits or redeploys after 10:00 PM; repo shared with the organizers.

---

## 15. Ranked failure modes (read with §1 before coding)

Ranked by what they cost; infrastructure failures zero everything.

1. **Service down or restarted during the 48 hours.** In-memory state is lost and every check fails until it recovers; there are no reruns.
2. **Wrong rule compilation.** One wrong keyword or operator damages facts (18), rule engine (14) and Taka (12) on every event it touches.
3. **Missing or wrong facts values.** The biggest dimension; every value is graded separately.
4. **More than one worker, or no per-session serialization.** Concurrency (12) and ledger (10) collapse.
5. **Gap-timeout chains that push a request past 8 s.** Timeouts fail every check on that event.
6. **Guessing the multi-match combination instead of asking.** Hits rule engine and Taka (§13).
7. **Adding your own fraud logic.** Guaranteed wrong answers (§1).
8. **LLM credits or rate limits running out mid-evaluation.** Every RULES_UPDATE after that becomes a 422.

---

## 16. Graded edge cases — complete checklist by dimension

Weights in parentheses. This is the acceptance criteria; §11 turns it into tests.

### Out-of-order handling (12)

- A held request answers only after its own seq is processed, not on arrival.
- The ruleset for an event is decided by seq, not arrival order; a RULES_UPDATE inside an out-of-order wave applies at its seq.
- After the gap timeout (`gap_timeout_ms`), give up the missing seq and process the waiting ones.
- A late copy of a given-up seq (arriving 4 s or more later) gets `409 STALE_SEQ`.
- Two or more consecutive missing seqs chain their timers; the total wait must stay under 8 s.
- An invalid (400) event at the head does not advance `next_seq`; its valid copy may come later or never.
- A missing seq just before SESSION_END still times out normally.
- Each session waits independently; never a global lock or a global queue.
- Start compiling a RULES_UPDATE on arrival, not when its turn comes.

### Idempotency (9)

- A duplicate returns the first stored response exactly, even after a RULES_UPDATE, freeze or verdict.
- A duplicate arriving while the original is still parked must wait for and reuse the original's result; never process it twice.
- A duplicate of a 422 gets 422 again.
- A duplicate SESSION_START gets the ACK and must not reset the night.
- A duplicate ANALYST_VERDICT has no second money effect.
- Duplicates never enter history, so they never count in features.
- Compare payloads as parsed, canonical JSON: key order and whitespace must not trigger `PAYLOAD_MISMATCH` (`received_at` inclusion still open, §13).
- An invalid 400 event isn't stored, so a re-send is simply re-validated.

### Concurrency (12)

- Thirty simultaneous withdrawals on one account, processed in seq order, must never overdraw.
- A HOLD's reservation lowers available balance for the very next event.
- Several nights run at once; a slow one must not block the others.
- Use an async LLM client; a synchronous call blocks every session.
- Feature scans use per-key indexes, not a full-history scan for every feature.
- Run one process and one worker.

### Ledger (10)

- Available balance = opening balance + credits − approved debits − open reservations.
- The frozen check comes before the funds check.
- Insufficient funds means `available < amount`; equal is allowed.
- DECLINE changes nothing, but `balance_after` is still returned.
- Money-in is always credited, even to a frozen account, and returns `balance_after`.
- An approved INTERNAL transfer credits the receiver immediately, even if the receiver is frozen.
- A held INTERNAL transfer credits the receiver only on a LEGIT verdict.
- FRAUD on an open hold releases the reservation; LEGIT captures it.
- A verdict on something that isn't an open hold (already resolved, never processed, given up, future, or not a money event) has no money effect.
- Hold capacity is bucketed by the `ts` hour in Dhaka of the held event, and capacity never comes back.
- A HOLD turned into APPROVE at step 5 debits money and uses no capacity.
- After a freeze, every later money-out event gets `ACCOUNT_FROZEN`.
- Amounts can exceed 32 bits. Python handles this, but don't cast to float.

### Validation (7)

- `amount` that is `true`, 0, negative, `100.0` or `"100"` gets `INVALID_FIELD`. In Python, `isinstance(True, int)` is true, so check bool explicitly.
- A required field that is `null` gets `MISSING_FIELD`. `memo` may be null or absent.
- A missing `counterparty.first_seen` key gets `MISSING_FIELD`; a `null` value is valid.
- Timestamps with `Z`, milliseconds, another offset or an impossible date get `INVALID_FIELD`.
- A body that is a JSON array, empty, or not JSON gets `MALFORMED_JSON`.
- An unknown type gets `UNKNOWN_TYPE`. Bad enums (rail, entry_mode, verdict, segment, age_band) or a non-bool `success` get `INVALID_FIELD`.
- An INTERNAL transfer to an X- account, or to an account not in `config.accounts`, gets `UNKNOWN_ACCOUNT`.
- Validate nested customer, counterparty, merchant and beneficiary fields too.
- An invalid event changes no state, isn't stored, and doesn't take its seq's turn.
- Parse the body regardless of the Content-Type header; ignore extra fields.

### Isolation (6)

- The same customer and account ids reappear in other nights with different balances and rules.
- No global counters, history, freezes or fraud-payee sets; only the compile cache may be global.
- Keep a session's state after SESSION_END so late duplicates still get their stored answers.

### Facts and features (18)

- Echo every built-in fact and `f.*` keyword read by any enabled rule, even rules never reached because of a stop; use `null` for missing values.
- Never echo `event.*` fields, disabled rules' facts, or undefined names.
- Responses from steps 2 and 3, and from non-money events, carry `facts: {}`.
- Some features include the current event, but only if it qualifies: `f.agents_90m`, `f.cp_senders_30m`, `f.card_max_120m`, `f.out_sum_30m_inc`, `f.senders_15m`, `f.senders_to_cp_60m`.
- "Missing if none" (max, mins-since, last-* features) gives `null`. "0 if none" (counts, sums) gives `0`. Mixing these up is easy.
- If the current event lacks the feature's key, the feature is missing (card features on a TRANSFER, device features on a CARD_TXN).
- Windows include both ends: `ts ∈ [t−W, t]`. Minutes-since values are floored and can be 0.
- `f.last_memo` uses the latest transfer only; if that transfer has no memo, the feature is missing — don't fall back to an older memo.
- History includes events with every decision (declined, held, frozen, insufficient funds) and non-money events.
- History always starts at the beginning of the night, so store everything from seq 1.
- `f.cust_amt_60m` counts LOGIN events but skips them because they have no amount.
- `f.out_new_sum_90m` counts only transfers whose `first_seen` is null; `f.dev_big_60m` needs `amount ≥ 10000`; `f.small_card_10m` needs `amount ≤ 100`.
- Distinct counts treat different JSON types as different values.
- `account.balance` is the available balance before this event, after reservations.
- `txn.hour` uses Dhaka time; `txn.geo_is_home` is an exact match and is missing on CARD_TXN and BILL_PAY.
- `txn.amount_pct_of_monthly_avg` is floored, with `max(1, avg)` so an average of 0 works.
- `counterparty.first_seen_days` counts calendar days in Dhaka.
- `counterparty.confirmed_fraud` is `false`, not `null`, on transfers to payees without a FRAUD verdict.
- `counterparty.*` facts are missing on non-transfer events.

### Rule engine (14)

- Sort by priority, then by id in codepoint order; skip disabled rules completely.
- Stop takes effect only when the rule matched.
- A missing fact makes every operator false except `is_missing`, including `neq` and `not_in`; a surrounding `not` flips that to true.
- Booleans are never numbers, and strings are compared exactly and case-sensitively.
- `contains_any` normalizes both sides (NFC and lowercase); a non-string fact gives false, an empty-string element matches any present string, and an empty list gives false.
- `in`/`not_in` never match elements of a different type; empty `in` is false and empty `not_in` is true.
- Empty `all` is true and empty `any` is false.
- No match gives the default decision with `[default.reason]` and `matched_rules: []`.
- The multi-match combination, duplicate reasons and NONE handling are unconfirmed — ask the organizers (§13); don't guess.
- Freeze applies only when the final decision is DECLINE and any matched DECLINE rule has `freeze: true`.

### Rule compiler (feeds every dimension)

- Windows decide the keyword: failed logins in 25 minutes is `f.failed_25m`, but 20/30/45/60 use `f.failed_logins_{N}m`; outgoing count over 60 minutes is `f.out_cnt_60m`.
- Including or excluding the current event decides the keyword: `f.payers_60m` versus `f.senders_to_cp_60m`, and `f.out_sum_30m` versus `f.out_sum_30m_inc`.
- An undefined window or concept (a 50-minute window, a "risk score") must compile to a missing fact, never an approximation.
- When the desk names a type ("the number 1", the string "7000"), the value keeps that type, so the leaf deliberately never matches.
- Quoted values, including Bangla, are copied exactly; negative and very large numbers must survive.
- The outcome can come first or last; freeze is `false` unless said; stop is always said.
- "It is not the case that …" covers the whole group it's said over.
- Determinism: temperature 0, cache by text, validate every keyword and operator, retry once.
- Memos must never be sent to the LLM; they are data.

### Infrastructure (not a dimension — failures here zero everything)

- Use always-on hosting with one worker; a host that sleeps or restarts mid-night wipes state.
- `/health` must return exactly `{"status":"ok"}` with HTTP 200.
- Catch every exception; a 500 or a non-JSON body fails all checks on that event.
- Keep enough LLM credits and rate limit for 48 hours, and have a backup provider or model ready.
- Watch memory over 48 hours, but don't evict live sessions.
- Make no commits or redeploys after 10:00 PM, and share the repo with the organizers.
