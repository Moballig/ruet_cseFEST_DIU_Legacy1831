"""English -> compiled rule: LLM + cache + double-compile check (plan §7).

Each rule text compiles independently and in parallel; global cache keyed by
sha256(text) (identical text -> identical rule across nights). Two calls in
parallel; canonical JSON differs -> third call, majority wins. Prompt carries
the full keyword table, plan §1.7 conventions, outcome words, the P-03 example
and the §7 traps. Hard timeout ~6 s; total failure -> 422 COMPILATION_FAILED
(stored, so duplicates replay it): SESSION_START falls back to the default night,
RULES_UPDATE keeps the previous ruleset.
"""
from __future__ import annotations

from typing import Any

from nightwatch.rules.keywords import KEYWORDS
from nightwatch.rules.schema import RuleError, validate_rule

PROMPT_SECTIONS = ("keyword_table", "conventions", "outcome_words", "example_p03", "traps")
COMPILE_TIMEOUT_S = 6.0


async def compile_ruleset(version: str, rules: list[dict[str, Any]], *, default: dict[str, Any]) -> dict[str, Any]:
    """Compile every enabled rule text in parallel -> {"version","default","rules"}."""
    ...


async def compile_one(text: str) -> dict[str, Any]:
    """Double-compile + majority vote for a single rule text; cached by sha256(text)."""
    ...


def _cache_key(text: str) -> str:
    """sha256 of the raw rule text."""
    ...
