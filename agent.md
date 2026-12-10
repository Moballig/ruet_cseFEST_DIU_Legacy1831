# AGENTS.md

Instructions for any agent working in this repo.

- **Start here:** [context.md](context.md) for project facts, the linked file map, and the
  non-negotiables; [Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md](Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md)
  is the source of truth for behavior; [claude.md](claude.md) for tool-specific notes.
- **Stack:** Python 3.12, FastAPI, uvicorn `--workers 1`, orjson, httpx. Deps live only in
  [requirements.txt](requirements.txt); secrets only in `.env` (see [.env.example](.env.example)).
- **Commands:** `.venv/bin/uvicorn nightwatch.app:app --workers 1` ·
  `.venv/bin/python tests/replay.py` · `.venv/bin/pytest tests/test_compiler.py` ·
  `.venv/bin/python tests/load.py`.
- **Rules:** implement plan §1 exactly (seq order, single worker, byte-for-byte duplicates,
  no invented fraud logic, `bool` ≠ `int`, 8 s budget). New logic goes in the module that owns
  it per the [context.md](context.md) file map — no duplicate guards, no stray helpers.
- **Definition of done:** Night 0 replay 100% green, scenario stubs filled, lint/typecheck clean,
  plan §13 decisions logged in [README.md](README.md).
