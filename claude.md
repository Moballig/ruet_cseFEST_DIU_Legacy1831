# CLAUDE.md

Instructions for Claude (and Claude Code) working in this repo.

1. **Read first:** [context.md](context.md) (facts, file map, invariants) and the
   [implementation plan](Docs/NIGHT_WATCH_IMPLEMENTATION_PLAN.md) — the plan is the source of truth.
2. **Required skills (plan §0):** load `github.com/DietrichGebert/ponytail` for all planning and
   implementation; load `github.com/nextlevelbuilder/ui-ux-pro-max-skill` for any UI surface
   (only the optional `/debug` page — nothing else is judged).
3. **Commands:** install `requirements.txt` into `.venv`; run `uvicorn nightwatch.app:app --workers 1`
   (never more workers); verify with `python tests/replay.py` (must be 100% green) and
   `pytest tests/test_compiler.py`.
4. **Hard rules (plan §1):** strict `seq` order · duplicates replay the first stored response
   byte-for-byte · no fraud logic beyond the rule text · `bool` is not `int` · every `/decide`
   under 8 s · one in-memory process only.
5. **Scope:** follow the build order in plan §12; keep plan §13 ambiguities isolated in
   `rules/engine.py::combine` and record decisions in [README.md](README.md). Never add
   dependencies beyond `requirements.txt`.
