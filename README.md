# Night Watch

Deterministic fraud-decision service — RUET CSE Fest 2K27 · Byte City AI Hackathon · Mission 01.

- Implementation plan (source of truth): [Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md](Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md)
- Agent context: [context.md](context.md) · [claude.md](claude.md) · [agent.md](agent.md)
- Problem set: `problem_set/` (statement, rule language, Night 0 fixture)

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # add the LLM key
.venv/bin/uvicorn nightwatch.app:app --workers 1 --port 8000
```

`GET /health` → `{"status":"ok"}`. `POST /decide` → one event, one response.

## Test

```bash
.venv/bin/python tests/replay.py            # Night 0 + all scenarios (must be 100% green)
.venv/bin/pytest tests/test_compiler.py     # R-1/R-2 compile == §1.7 reference
.venv/bin/python tests/load.py              # p99 latency under 8 s
```

## Deploy (plan §2, §14)

Always-on host (Railway / Fly.io with auto-stop off / small VPS), single worker,
LLM key in env, skeleton `/health` + ACK `/decide` first, redeploy often.

## Open decisions (plan §13 — log final choices here)

- Multiple matched rules: most severe wins (DECLINE > HOLD > APPROVE);
  `reason_codes` de-duplicated in evaluation order, dropping `NONE` when any fraud reason is present;
  freeze applies when final decision is `DECLINE` and any matched `DECLINE` rule has `freeze: true`. **Confirm with organizers.**
- Duplicate payload hash: `received_at` excluded (default).
- Gap timer: starts at arrival of the first later waiting event.
