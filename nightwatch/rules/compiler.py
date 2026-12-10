"""English -> compiled rule: deterministic §1.7 parser + cache + optional LLM fallback (plan §7).

Each rule text compiles independently and in parallel; global cache keyed by
sha256(text). Deterministic parser handles Rule Language §1.7 conventions directly
(<1 ms, zero API dependency); if an unrecognized phrasing appears and ANTHROPIC_API_KEY
is set, falls back to parallel double-compile LLM calls with majority vote and schema check.
Total failure -> ApiError(COMPILATION_FAILED, 422).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from typing import Any

import httpx

from nightwatch.rules.keywords import KEYWORDS
from nightwatch.rules.schema import RuleError, validate_rule
from nightwatch.validate import COMPILATION_FAILED, ApiError

PROMPT_SECTIONS = ("keyword_table", "conventions", "outcome_words", "example_p03", "traps")
COMPILE_TIMEOUT_S = 6.0

_CACHE: dict[str, dict[str, Any]] = {}

_REASON_PHRASES: list[tuple[str, str]] = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]

_DECISION_PHRASES: list[tuple[str, str]] = [
    ("decline", "DECLINE"),
    ("hold", "HOLD"),
    ("approve", "APPROVE"),
]

_ENUM_PLAIN: dict[str, dict[str, str]] = {
    "event.rail": {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"},
    "event.entry_mode": {"online": "ONLINE", "pos": "POS"},
    "event.verdict": {"fraud": "FRAUD", "legit": "LEGIT"},
    "event.customer.segment": {
        "student": "STUDENT",
        "salaried": "SALARIED",
        "business": "BUSINESS",
        "elderly": "ELDERLY",
        "expat_family": "EXPAT_FAMILY",
        "expat family": "EXPAT_FAMILY",
        "general": "GENERAL",
    },
    "event.customer.age_band": {
        "18-25": "18-25",
        "18 to 25": "18-25",
        "26-35": "26-35",
        "26 to 35": "26-35",
        "36-45": "36-45",
        "36 to 45": "36-45",
        "46-59": "46-59",
        "46 to 59": "46-59",
        "60+": "60+",
        "60 or more": "60+",
        "aged 60 or more": "60+",
    },
    "event.type": {
        "login": "LOGIN",
        "device change": "DEVICE_CHANGE",
        "sim swap": "SIM_SWAP",
        "password reset": "PASSWORD_RESET",
        "beneficiary add": "BENEFICIARY_ADD",
        "transfer": "TRANSFER",
        "mfs cash-out": "MFS_CASHOUT",
        "mfs cashout": "MFS_CASHOUT",
        "card payment": "CARD_TXN",
        "bill payment": "BILL_PAY",
        "salary credit": "SALARY_CREDIT",
        "incoming remittance": "REMITTANCE_IN",
        "analyst verdict": "ANALYST_VERDICT",
    },
}


def _cache_key(text: str) -> str:
    """sha256 of the raw rule text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Deterministic Rule Language §1.7 parser
# ---------------------------------------------------------------------------

def _mask_quotes_and_parens(s: str) -> tuple[str, list[str], list[str]]:
    """Replace double-quoted strings and parenthetical clauses with placeholders."""
    quotes: list[str] = []
    parens: list[str] = []

    def _q_sub(m: re.Match[str]) -> str:
        idx = len(quotes)
        quotes.append(m.group(1))
        return f"__Q{idx}__"

    # Match double quotes preserving content verbatim
    masked = re.sub(r'"([^"]*)"', _q_sub, s)

    def _p_sub(m: re.Match[str]) -> str:
        idx = len(parens)
        parens.append(m.group(0))
        return f"__P{idx}__"

    masked = re.sub(r"\([^()]*\)", _p_sub, masked)
    return masked, quotes, parens


def _unmask(s: str, quotes: list[str], parens: list[str]) -> str:
    s = re.sub(r"__P(\d+)__", lambda m: parens[int(m.group(1))], s)
    s = re.sub(r'__Q(\d+)__', lambda m: f'"{quotes[int(m.group(1))]}"', s)
    return s


def _extract_outcome_and_condition(text: str) -> tuple[str, dict[str, Any], bool]:
    """Split a §1.7 rule text into (condition_text, then_dict, stop_bool)."""
    masked, quotes, parens = _mask_quotes_and_parens(text.strip())
    low = masked.lower()

    # Find stop flag
    stop: bool | None = None
    if re.search(r"(?:don't|do not) check any further rules", low):
        stop = True
    elif re.search(r"keep checking the rest", low):
        stop = False
    if stop is None:
        raise RuleError("missing stop flag in rule text")

    # Find decision
    decision: str | None = None
    for word, code in _DECISION_PHRASES:
        if re.search(rf"\b{word}\b(?:\s+it)?", low):
            decision = code
            break
    if decision is None:
        raise RuleError("missing decision in rule text")

    # Find reason
    reason: str | None = None
    for phrase, code in _REASON_PHRASES:
        if phrase in low:
            reason = code
            break
    if reason is None:
        raise RuleError("missing reason in rule text")

    freeze = bool(re.search(r"\bfreeze the account\b", low))
    then: dict[str, Any] = {"decision": decision, "reason": reason}
    if decision == "DECLINE" and freeze:
        then["freeze"] = True
    elif freeze and decision != "DECLINE":
        raise RuleError("freeze only allowed on DECLINE")

    # Remove stop sentences / clauses and outcome clause to isolate condition text
    # Case A: "If <cond>, then <outcome>..." or "If <cond>, <outcome>..."
    # Case B: "<outcome> when/if <cond>. <stop sentence>"
    cond_raw = _isolate_condition(masked)
    cond_text = _unmask(cond_raw, quotes, parens).strip()
    return cond_text, then, stop


def _isolate_condition(masked: str) -> str:
    # Split into sentences by ". " or trailing "."
    sentences = [s.strip() for s in re.split(r"\.(?=\s|$)", masked) if s.strip()]
    kept: list[str] = []
    for sent in sentences:
        low = sent.lower()
        # Drop pure stop sentences like "Once that matches, don't check any further rules"
        if re.match(
            r"^(?:once|when)\s+(?:that|it|this(?:\s+rule)?)\s+matches\b", low
        ) and (
            "check any further rules" in low or "keep checking the rest" in low
        ):
            continue
        kept.append(sent)

    joined = ". ".join(kept)
    # Remove trailing stop clause
    joined = re.sub(
        r",?\s*(?:and\s+)?(?:don't|do not)\s+check\s+any\s+further\s+rules\s*$",
        "",
        joined,
        flags=re.IGNORECASE,
    )
    joined = re.sub(
        r",?\s*(?:and\s+)?keep\s+checking\s+the\s+rest\s*$",
        "",
        joined,
        flags=re.IGNORECASE,
    )

    # Pattern 1: "If <cond>, then <outcome>" or "If <cond>, <outcome>"
    m_then = re.match(
        r"^if\s+(.+?)(?:,\s*then\s+|,\s+)(?:approve|hold|decline)\b.*$",
        joined,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_then:
        return m_then.group(1).strip()

    # Pattern 2: "<outcome> when/if <cond>"
    m_when = re.match(
        r"^(?:approve|hold|decline)\b.+?\b(?:when|if)\s+(.+)$",
        joined,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_when:
        return m_when.group(1).strip()

    # Fallback: strip leading "if " and trailing outcome phrase
    stripped = re.sub(r"^if\s+", "", joined, flags=re.IGNORECASE)
    stripped = re.sub(
        r",?\s*(?:then\s+)?(?:approve|hold|decline)\s+it\b.*$",
        "",
        stripped,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return stripped.strip()


def _split_top_level(masked: str, sep_pattern: str) -> list[str]:
    """Split masked string by regex sep_pattern without breaking inside value lists."""
    parts = re.split(sep_pattern, masked, flags=re.IGNORECASE)
    return [p.strip(" ,.") for p in parts if p and p.strip(" ,.")]


def _parse_condition(text: str) -> dict[str, Any]:
    text = text.strip().rstrip(".")
    masked, quotes, parens = _mask_quotes_and_parens(text)
    low = masked.lower()

    # Empty condition conventions (§1.7)
    if "empty list of conditions" in low:
        if "always true" in low or "all of" in low:
            return {"all": []}
        return {"any": []}

    # Spoken list headers: "three things come together: A, B, and C" / "all of these: ..." / "any one of these: ..."
    m_hdr = re.match(
        r"^(?:(?:the\s+)?(?:following\s+)?)?(?:all\s+of\s+these|all\s+of\s+the\s+following|"
        r"(?:\w+\s+things(?:\s+come\s+together|\s+hold|\s+are\s+true)?))\s*:\s*(.+)$",
        masked,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_hdr:
        items = _split_list_items(_unmask(m_hdr.group(1), quotes, parens))
        return {"all": [_parse_condition(item) for item in items]}

    m_any_hdr = re.match(
        r"^(?:any\s+(?:one\s+)?of\s+(?:these|the\s+following)|at\s+least\s+one\s+of\s+(?:these|the\s+following))\s*:\s*(.+)$",
        masked,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_any_hdr:
        items = _split_list_items(_unmask(m_any_hdr.group(1), quotes, parens))
        return {"any": [_parse_condition(item) for item in items]}

    # Negation wrapper: "it is not the case that ..."
    m_not = re.match(r"^it\s+is\s+not\s+the\s+case\s+that\s+(.+)$", masked, flags=re.IGNORECASE | re.DOTALL)
    if m_not:
        return {"not": _parse_condition(_unmask(m_not.group(1), quotes, parens))}

    # Top-level explicit "and on top of (both/all of) (those/that)" / ", and " / " and " (when not inside "both...and" or "is one of...")
    # First check "both ... and ..."
    and_parts = _split_combinator(masked, "and")
    if len(and_parts) > 1:
        return {"all": [_parse_condition(_unmask(p, quotes, parens)) for p in and_parts]}

    or_parts = _split_combinator(masked, "or")
    if len(or_parts) > 1:
        return {"any": [_parse_condition(_unmask(p, quotes, parens)) for p in or_parts]}

    # Strip "both " or "either " wrappers if single group remained
    if low.startswith("both "):
        return _parse_condition(_unmask(masked[5:], quotes, parens))
    if low.startswith("either "):
        return _parse_condition(_unmask(masked[7:], quotes, parens))

    return _parse_leaf(_unmask(masked, quotes, parens))


def _split_list_items(body: str) -> list[str]:
    """Split a colon-list body like 'A, B, and C' or 'A; B; C' respecting quotes/parens and nested 'either...or'."""
    masked, quotes, parens = _mask_quotes_and_parens(body)
    # Split on top-level "; " or ", and " or ", or " or ", " (when not inside "either X or Y" / "one of: X, Y" / "contains any of these...")
    tokens: list[str] = []
    cur: list[str] = []
    in_either = 0
    in_list_kw = False
    i = 0
    words = re.split(r"(\s+|,|;)", masked)
    for idx, tok in enumerate(words):
        tl = tok.lower()
        if tl == "either":
            in_either += 1
        elif tl == "or" and in_either > 0:
            in_either -= 1
        if tl in ("these:", "following:", "of:"):
            in_list_kw = True

        # Determine if tok is a list-item delimiter
        if tok == ";" and in_either == 0:
            in_list_kw = False
            tokens.append("".join(cur).strip())
            cur = []
            continue
        if tok == "," and in_either == 0 and not in_list_kw:
            # Look ahead past whitespace: if next non-space word is "and" or "or" (and not part of "or more"/"or less")
            rest = "".join(words[idx + 1 :]).lstrip()
            rest_low = rest.lower()
            if rest_low.startswith("and ") or (rest_low.startswith("or ") and not re.match(r"^or\s+(?:more|less)\b", rest_low)):
                tokens.append("".join(cur).strip())
                cur = []
                # skip following spaces and the connector word
                continue
            # Also split on plain comma between clauses if next clause starts a new subject/combinator
            if re.match(r"^(?:it's|its|it\s+is|the\s+|this\s+|either\s+|both\s+|not\s+|there\s+)", rest_low):
                tokens.append("".join(cur).strip())
                cur = []
                continue
        if idx > 0 and words[idx - 1] == "," and len(cur) == 0 and tl in ("and", "or"):
            continue
        cur.append(tok)
    if cur:
        tail = "".join(cur).strip()
        if tail:
            tokens.append(tail)
    return [_unmask(t, quotes, parens) for t in tokens if t]


def _split_combinator(masked: str, kind: str) -> list[str]:
    """Split a masked clause at top-level 'and' or 'or' boundaries, avoiding 'X or more/less' and value lists."""
    # Protect "X or more", "X or less", "missing or null", "transfers or logins", "either X or Y" (when splitting on 'and')
    protected = masked
    placeholders: list[str] = []

    def _protect(pattern: str, s: str) -> str:
        def _sub(m: re.Match[str]) -> str:
            idx = len(placeholders)
            placeholders.append(m.group(0))
            return f"__K{idx}__"
        return re.sub(pattern, _sub, s, flags=re.IGNORECASE)

    # Protect number/comparison phrases & multi-word feature nouns containing and/or
    protected = _protect(
        r"\b-?\d+(?:\s*(?:taka|minutes?|mins?|days?|times?))?(?:\s+ago)?\s+or\s+(?:more|less)\b",
        protected,
    )
    protected = _protect(r"\bmissing\s+or\s+null\b", protected)
    protected = _protect(r"\btransfers\s+or\s+(?:logins|mfs\s+cash-?outs)\b", protected)
    protected = _protect(r"\blogins\s+or\s+transfers\b", protected)
    protected = _protect(r"\b(?:is\s+one\s+of|is\s+none\s+of|contains\s+any\s+of\s+these[^:]*)\s*:.*$", protected)
    if kind == "and":
        protected = _protect(r"\beither\s+.+?\s+or\s+(?:(?!\band\b).)+", protected)

    if kind == "and":
        # Remove leading "both " if balanced with an " and "
        sep = r",?\s*\band\s+(?:on\s+top\s+of\s+(?:both|all)\s+of\s+(?:those|that)\s+)?|,\s+and\s+"
        # Only split on bare "and" if it separates clauses (look for verb/comparison on both sides)
        raw_parts = re.split(sep, protected, flags=re.IGNORECASE)
        if len(raw_parts) > 1:
            parts = [p.strip(" ,") for p in raw_parts if p.strip(" ,")]
            if parts and parts[0].lower().startswith("both "):
                parts[0] = parts[0][5:].strip()
            if len(parts) > 1 and all(_looks_like_clause(p, placeholders) for p in parts):
                return [_restore_k(p, placeholders) for p in parts]
        return [masked]

    # kind == "or"
    sep = r",?\s*\bor\b\s+"
    raw_parts = re.split(sep, protected, flags=re.IGNORECASE)
    if len(raw_parts) > 1:
        parts = [p.strip(" ,") for p in raw_parts if p.strip(" ,")]
        if parts and parts[0].lower().startswith("either "):
            parts[0] = parts[0][7:].strip()
        if len(parts) > 1 and all(_looks_like_clause(p, placeholders) for p in parts):
            return [_restore_k(p, placeholders) for p in parts]
    return [masked]


def _restore_k(s: str, placeholders: list[str]) -> str:
    while True:
        nxt = re.sub(r"__K(\d+)__", lambda m: placeholders[int(m.group(1))], s)
        if nxt == s:
            return nxt
        s = nxt


def _looks_like_clause(part: str, placeholders: list[str]) -> bool:
    s = _restore_k(part, placeholders).lower()
    markers = (
        " is ", " was ", " were ", " has ", " have ", " had ", " equals ", " equal ",
        " more than ", " less than ", " at least ", " no more than ", " or more", " or less",
        " missing", " contains ", " one of", " none of", " never paid", " sent ", " made ",
        " failed ", " swapped ", " reset ", " added ", " confirmed", "__k",
    )
    return any(m in s for m in markers)


# ---------------------------------------------------------------------------
# Leaf parser: extract fact keyword, operator, and typed value
# ---------------------------------------------------------------------------

def _parse_value_token(raw: str, expected_type: str | None = None) -> Any:
    s = raw.strip().rstrip(".")
    low = s.lower()
    # Explicit type prefixes (§1.7): "the number 1", 'the string "7000"'
    m_num = re.match(r"^the\s+number\s+(-?\d+)$", low)
    if m_num:
        return int(m_num.group(1))
    m_str = re.match(r'^the\s+string\s+"([^"]*)"$', s, flags=re.IGNORECASE)
    if m_str:
        return m_str.group(1)
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    m_q = re.match(r'^"([^"]*)"$', s)
    if m_q:
        return m_q.group(1)
    m_int = re.match(r"^(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?$", low)
    if m_int:
        return int(m_int.group(1))
    # Plain enum mapping
    if expected_type and expected_type in _ENUM_PLAIN:
        for k, v in _ENUM_PLAIN[expected_type].items():
            if k in low:
                return v
    return s


def _parse_value_list(raw: str, fact: str) -> list[Any]:
    low = raw.lower()
    if "empty list" in low:
        return []
    # Split respecting double quotes
    items: list[str] = []
    cur: list[str] = []
    in_q = False
    for ch in raw:
        if ch == '"':
            in_q = not in_q
            cur.append(ch)
        elif ch == "," and not in_q:
            items.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        items.append("".join(cur).strip())

    # Handle "A and B" or "A or B" when not quoted commas
    expanded: list[str] = []
    for item in items:
        item = re.sub(r"^(?:and|or)\s+", "", item, flags=re.IGNORECASE).strip()
        if item:
            expanded.append(item)
    return [_parse_value_token(it, fact) for it in expanded]


def _match_fact(clause: str) -> str:
    """Map a §1.7/§2 English phrase to a keyword or undefined.<slug>."""
    low = clause.lower()

    # Check window numbers in text
    win_m = re.search(r"\b(\d+)\s+minutes?\b", low)
    win = int(win_m.group(1)) if win_m else None

    # --- Built-in facts ---
    if "sim" in low and "swap" in low and ("ago" in low or "since" in low or "minutes" in low):
        return "f.mins_since_sim_swap"
    if "device change" in low and ("ago" in low or "since" in low or "minutes" in low):
        return "f.mins_since_device_change"
    if "password" in low and "reset" in low:
        if "method" in low or "how" in low:
            if "latest earlier" in low or "last" in low or "previous" in low:
                return "f.last_reset_method"
            return "event.method"
        if "ago" in low or "since" in low or "minutes" in low:
            return "f.mins_since_reset"
    if "beneficiary" in low and ("minutes" in low or "since" in low or "ago" in low) and "added" in low:
        return "counterparty.mins_since_beneficiary_add"

    # --- Failed logins & login features ---
    if "failed" in low and ("log in" in low or "login" in low):
        if "ago" in low or "since" in low and "minutes" in low and win is None:
            return "f.mins_since_fail"
        if "same device" in low or "this device" in low:
            if win == 30:
                return "f.dev_fail_30m"
            return f"undefined.dev_fail_{win}m" if win else "undefined.dev_fail"
        if win == 25:
            return "f.failed_25m"
        if win in (20, 30, 45, 60):
            return f"f.failed_logins_{win}m"
        if win is not None:
            return f"undefined.failed_logins_{win}m"
        return "f.mins_since_fail"

    if ("successful login" in low or ("log in" in low and "success" in low)) and ("ago" in low or "since" in low):
        return "f.mins_since_login"

    # --- Outgoing payment aggregates ---
    is_outgoing_phrase = (
        "outgoing payment" in low
        or ("transfer" in low and "cash-out" in low and "card payment" in low and "bill payment" in low)
    )
    if is_outgoing_phrase:
        if "since" in low or "ago" in low or "latest earlier" in low:
            return "f.mins_since_out"
        if "sum" in low or "total" in low:
            if "also counts" in low or "including this" in low or "including the current" in low:
                return "f.out_sum_30m_inc" if win == 30 else f"undefined.out_sum_{win}m_inc"
            if win in (15, 30, 60, 90):
                return f"f.out_sum_{win}m"
            return f"undefined.out_sum_{win}m"
        if win == 60:
            return "f.out_cnt_60m"
        if win in (10, 15, 20, 25, 30):
            return f"f.out_count_{win}m"
        return f"undefined.out_count_{win}m"

    # --- Card features ---
    if "card payment" in low and "same card" in low:
        if "largest" in low or "max" in low:
            if win == 120:
                return "f.card_max_120m"
            if win == 30:
                return "f.card_max_30m"
            return f"undefined.card_max_{win}m"
        if "at most 100" in low or "100 or less" in low or "small" in low:
            return "f.small_card_10m" if win == 10 else f"undefined.small_card_{win}m"
        card_map = {5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m", 30: "f.card_30m"}
        if win in card_map:
            return card_map[win]
        return f"undefined.card_{win}m"

    # --- MFS cashout features ---
    if "mfs" in low and ("cash-out" in low or "cashout" in low or "agent" in low):
        if "different" in low and "agent" in low:
            return "f.agents_90m" if win == 90 else f"undefined.agents_{win}m"
        if "largest" in low or "max" in low:
            return "f.cash_max_45m" if win == 45 else f"undefined.cash_max_{win}m"
        if "same customer" in low and win == 60:
            return "f.cash_count_60m"
        if "same account" in low and win == 10:
            return "f.cashouts_10m"
        if "agent" in low:
            return "event.agent_id"

    # --- Bill features ---
    if "bill payment" in low and "same account" in low:
        return "f.bills_20m" if win == 20 else f"undefined.bills_{win}m"

    # --- Device features ---
    if "same device" in low:
        if "different" in low and "customer" in low:
            return "f.dev_people_60m" if win == 60 else f"undefined.dev_people_{win}m"
        if ("at least 10000" in low or "10000 or more" in low) and ("transfer" in low or "cash-out" in low):
            return "f.dev_big_60m" if win == 60 else f"undefined.dev_big_{win}m"
    if "different" in low and "device" in low and "same customer" in low:
        return "f.devices_60m" if win == 60 else f"undefined.devices_{win}m"
    if "new device" in low and ("latest earlier" in low or "device change" in low):
        return "f.new_device"

    # --- Payee / counterparty features & built-ins ---
    if "different" in low and ("account" in low or "sender" in low or "payer" in low) and "payee" in low:
        if win == 15:
            return "f.senders_15m"
        if win == 30:
            return "f.cp_senders_30m"
        if win == 60:
            if "does not count" in low or "not count" in low:
                return "f.payers_60m"
            return "f.senders_to_cp_60m"
        return f"undefined.senders_{win}m"

    if "confirmed" in low and ("fraud" in low or "fraudster" in low):
        return "counterparty.confirmed_fraud"
    if ("never paid before" in low or ("payee" in low and "new" in low)) and "sum" not in low:
        return "counterparty.is_new"
    if "first paid" in low and "days" in low:
        return "counterparty.first_seen_days"
    if "sum" in low and "transfer" in low and ("never paid" in low or "first_seen" in low or "new payee" in low):
        return "f.out_new_sum_90m" if win == 90 else f"undefined.out_new_sum_{win}m"
    if "largest" in low and "transfer" in low and "same account" in low:
        return "f.tr_max_60m" if win == 60 else f"undefined.tr_max_{win}m"
    if "sum" in low and ("transfers or logins" in low or "logins or transfers" in low):
        return "f.cust_amt_60m" if win == 60 else f"undefined.cust_amt_{win}m"

    # --- Memos ---
    if "memo" in low:
        if "latest earlier" in low or "last" in low or "previous" in low:
            if "cash-out" in low or "cashout" in low:
                return "f.last_out_memo"
            return "f.last_memo"
        return "event.memo"

    # --- Built-ins: balance, hour, geo, pct ---
    if "available balance" in low or "balance before" in low or "could still spend" in low:
        return "account.balance"
    if "hour" in low and ("dhaka" in low or "happened" in low or "clock" in low):
        return "txn.hour"
    if ("usual city" in low or "usual district" in low or "home" in low) and ("city" in low or "district" in low or "geo" in low or "place" in low or "where" in low):
        if "customer's usual" in low and "equals" not in low and "is" in low:
            return "txn.geo_is_home"
        if "is_home" in low or "same as" in low or "matches" in low or "home location" in low:
            return "txn.geo_is_home"
        return "event.customer.home_geo"
    if ("percent" in low or "%" in low) and "monthly" in low:
        return "txn.amount_pct_of_monthly_avg"

    # --- Event fields ---
    if "event type" in low or "type of event" in low or re.search(r"\bit(?:'s| is) a(?:n)?\s+(?:transfer|login|card payment|bill payment|mfs cash-out|sim swap|device change|password reset|beneficiary add|salary credit|incoming remittance|analyst verdict)\b", low):
        return "event.type"
    if "rail" in low or "sent by " in low or "npsb" in low or "beftn" in low or "rtgs" in low:
        return "event.rail"
    if "entry mode" in low or "card was used" in low or "online" in low or "pos" in low:
        return "event.entry_mode"
    if "biller" in low:
        return "event.biller_category"
    if "merchant" in low:
        if "country" in low:
            return "event.merchant.country"
        if "category" in low or "sells" in low:
            return "event.merchant.category"
        return "event.merchant.id"
    if "segment" in low or any(w in low for w in ("elderly", "salaried", "student", "business", "expat")):
        return "event.customer.segment"
    if "age band" in low or "aged " in low or any(b in low for b in ("18-25", "26-35", "36-45", "46-59", "60+")):
        return "event.customer.age_band"
    if "account age" in low or "account was opened" in low:
        return "event.customer.account_age_days"
    if "last active" in low or "since the customer was last active" in low:
        return "event.customer.last_active_days"
    if "average monthly" in low:
        return "event.customer.avg_monthly_out"
    if "payee" in low or "counterparty" in low:
        if "bank" in low:
            return "event.counterparty.bank"
        if "name" in low:
            return "event.counterparty.name"
        if "first_seen" in low or "first paid date" in low:
            return "event.counterparty.first_seen"
        return "event.counterparty.account_id"
    if "beneficiary" in low:
        if "bank" in low:
            return "event.beneficiary.bank"
        if "name" in low:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "source country" in low or "remittance came from" in low:
        return "event.source_country"
    if "salary" in low and "source" in low or "who paid the salary" in low:
        return "event.source"
    if "old device" in low or "before the change" in low:
        return "event.old_device_id"
    if "new device" in low or "after the change" in low:
        return "event.new_device_id"
    if "device" in low:
        return "event.device_id"
    if "card" in low:
        return "event.card_id"
    if "verdict" in low:
        return "event.verdict"
    if "ref_seq" in low or "referenced seq" in low:
        return "event.ref_seq"
    if "where this event was made" in low or "location" in low or "city" in low or "district" in low:
        return "event.geo"
    if "amount" in low:
        return "event.amount"
    if "success" in low or "login worked" in low:
        return "event.success"
    if "account" in low:
        return "event.account_id"
    if "customer" in low:
        return "event.customer.id"

    slug = re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:40] or "unknown"
    return f"undefined.{slug}"


def _parse_leaf(clause: str) -> dict[str, Any]:
    s = clause.strip()
    low = s.lower()

    # 1. is_missing
    if re.search(r"\bis\s+missing\s+or\s+null\b", low):
        fact_part = re.split(r"\bis\s+missing\s+or\s+null\b", s, flags=re.IGNORECASE)[0]
        return {"fact": _match_fact(fact_part), "op": "is_missing", "value": None}

    # 2. contains_any
    m_ca = re.search(r"\bcontains\s+any\s+of\s+these,\s*ignoring\s+case\s*:\s*(.+)$", s, flags=re.IGNORECASE)
    if m_ca:
        fact_part = s[: m_ca.start()]
        fact = _match_fact(fact_part)
        vals = _parse_value_list(m_ca.group(1), fact)
        return {"fact": fact, "op": "contains_any", "value": vals}

    # 3. in / not_in
    m_in = re.search(r"\bis\s+(one|none)\s+of(?:\s+these)?\s*:?\s*(.+)$", s, flags=re.IGNORECASE)
    if m_in:
        op = "in" if m_in.group(1).lower() == "one" else "not_in"
        fact_part = s[: m_in.start()]
        fact = _match_fact(fact_part)
        vals = _parse_value_list(m_in.group(2), fact)
        return {"fact": fact, "op": op, "value": vals}

    # 4. neq: "is not equal to X" / "is something other than X"
    m_neq = re.search(r"\b(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than)\s+(.+)$", s, flags=re.IGNORECASE)
    if m_neq:
        fact_part = s[: m_neq.start()]
        fact = _match_fact(fact_part)
        return {"fact": fact, "op": "neq", "value": _parse_value_token(m_neq.group(1), fact)}

    # 5. Comparisons (§1.7 exact words)
    # gte: "X or more" / "at least X"
    m_gte1 = re.search(r"\b(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?\s+or\s+more\b", s, flags=re.IGNORECASE)
    if m_gte1 and "aged 60 or more" not in low:
        fact = _match_fact(s[: m_gte1.start()] + " " + s[m_gte1.end() :])
        return {"fact": fact, "op": "gte", "value": int(m_gte1.group(1))}
    m_gte2 = re.search(r"\bat\s+least\s+(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?", s, flags=re.IGNORECASE)
    if m_gte2:
        fact = _match_fact(s[: m_gte2.start()] + " " + s[m_gte2.end() :])
        return {"fact": fact, "op": "gte", "value": int(m_gte2.group(1))}

    # lte: "X or less" / "no more than X"
    m_lte1 = re.search(
        r"\b(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?(?:\s+ago)?\s+or\s+less\b",
        s,
        flags=re.IGNORECASE,
    )
    if m_lte1:
        fact = _match_fact(s[: m_lte1.start()] + " minutes ago " + s[m_lte1.end() :] if "ago" in m_lte1.group(0).lower() else s[: m_lte1.start()] + " " + s[m_lte1.end() :])
        return {"fact": fact, "op": "lte", "value": int(m_lte1.group(1))}
    m_lte2 = re.search(r"\bno\s+more\s+than\s+(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?", s, flags=re.IGNORECASE)
    if m_lte2:
        fact = _match_fact(s[: m_lte2.start()] + " " + s[m_lte2.end() :])
        return {"fact": fact, "op": "lte", "value": int(m_lte2.group(1))}

    # gt: "more than X"
    m_gt = re.search(r"\bmore\s+than\s+(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?", s, flags=re.IGNORECASE)
    if m_gt:
        fact = _match_fact(s[: m_gt.start()] + " " + s[m_gt.end() :])
        return {"fact": fact, "op": "gt", "value": int(m_gt.group(1))}

    # lt: "less than X"
    m_lt = re.search(r"\bless\s+than\s+(-?\d+)(?:\s*(?:taka|minutes?|mins?|days?|times?))?", s, flags=re.IGNORECASE)
    if m_lt:
        fact = _match_fact(s[: m_lt.start()] + " " + s[m_lt.end() :])
        return {"fact": fact, "op": "lt", "value": int(m_lt.group(1))}

    # 6. eq: "equals X" / "is X"
    m_eq = re.search(r"\b(?:equals|is\s+equal\s+to)\s+(.+)$", s, flags=re.IGNORECASE)
    if m_eq:
        fact = _match_fact(s[: m_eq.start()])
        return {"fact": fact, "op": "eq", "value": _parse_value_token(m_eq.group(1), fact)}

    # 7. Plain-word / shorthand predicates (§1.7)
    if "transfer to a payee" in low and ("never paid" in low or "new" in low):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if "confirmed" in low and ("fraud" in low or "fraudster" in low):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
    if "sent by " in low:
        for k, v in _ENUM_PLAIN["event.rail"].items():
            if k in low:
                return {"fact": "event.rail", "op": "eq", "value": v}
    if "elderly customer" in low:
        return {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}
    if "aged 60 or more" in low:
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    for plain, code in _ENUM_PLAIN["event.type"].items():
        if re.search(rf"\bit(?:'s| is)\s+(?:a|an)\s+{re.escape(plain)}\b", low):
            return {"fact": "event.type", "op": "eq", "value": code}

    # Generic "X is Y"
    m_is = re.search(r"\bis\s+(.+)$", s, flags=re.IGNORECASE)
    if m_is:
        fact = _match_fact(s[: m_is.start()])
        if fact != "undefined.unknown":
            return {"fact": fact, "op": "eq", "value": _parse_value_token(m_is.group(1), fact)}

    raise RuleError(f"cannot parse condition leaf: {clause!r}")


def _parse_deterministic(text: str) -> dict[str, Any]:
    cond_text, then, stop = _extract_outcome_and_condition(text)
    when = _parse_condition(cond_text)
    compiled = {"when": when, "then": then, "stop": stop}
    validate_rule(compiled)
    return compiled


# ---------------------------------------------------------------------------
# Optional LLM fallback (only when ANTHROPIC_API_KEY is configured)
# ---------------------------------------------------------------------------

def _build_llm_prompt(text: str) -> str:
    kw_list = ", ".join(sorted(KEYWORDS.keys()))
    return (
        "Compile this Night Watch fraud rule text into EXACT JSON matching:\n"
        '{"when": <condition>, "then": {"decision": "APPROVE"|"HOLD"|"DECLINE", '
        '"reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE", '
        '"freeze"?: true}, "stop": bool}\n'
        "Rules: ONLY emit keywords from this list (otherwise use undefined.<name>): "
        f"{kw_list}\n"
        "Operators: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing, all, any, not.\n"
        'Types are strict ("the number 1" -> 1, "the string \\"7000\\"" -> "7000"). '
        "Omit freeze unless true on DECLINE. Output ONLY raw JSON.\n\n"
        f"Rule text: {text}"
    )


async def _call_anthropic(text: str, api_key: str) -> dict[str, Any]:
    model = os.getenv("RULE_COMPILER_MODEL", "claude-sonnet-4-5")
    async with httpx.AsyncClient(timeout=COMPILE_TIMEOUT_S) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 1024,
                "temperature": 0,
                "messages": [{"role": "user", "content": _build_llm_prompt(text)}],
            },
        )
        resp.raise_for_status()
        data = resp.json()
    raw = data["content"][0]["text"].strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL)
    parsed = json.loads(raw)
    validate_rule(parsed)
    return parsed


async def _llm_compile(text: str, api_key: str) -> dict[str, Any]:
    r1, r2 = await asyncio.gather(_call_anthropic(text, api_key), _call_anthropic(text, api_key))
    if _canonical(r1) == _canonical(r2):
        return r1
    r3 = await _call_anthropic(text, api_key)
    c1, c2, c3 = _canonical(r1), _canonical(r2), _canonical(r3)
    if c1 == c3 or c1 == c2:
        return r1
    if c2 == c3:
        return r2
    return r1


async def compile_one(text: str) -> dict[str, Any]:
    """Compile a single rule text; cached globally by sha256(text)."""
    key = _cache_key(text)
    if key in _CACHE:
        return _CACHE[key]

    try:
        compiled = _parse_deterministic(text)
        _CACHE[key] = compiled
        return compiled
    except RuleError:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise ApiError(COMPILATION_FAILED, 422)
        try:
            compiled = await asyncio.wait_for(_llm_compile(text, api_key), timeout=COMPILE_TIMEOUT_S)
        except Exception as exc:
            try:
                compiled = await asyncio.wait_for(_llm_compile(text, api_key), timeout=COMPILE_TIMEOUT_S)
            except Exception as exc2:
                raise ApiError(COMPILATION_FAILED, 422) from (exc2 or exc)
        _CACHE[key] = compiled
        return compiled


async def compile_ruleset(version: str, rules: list[dict[str, Any]], *, default: dict[str, Any]) -> dict[str, Any]:
    """Compile every enabled rule text in parallel -> {"version","default","rules"}."""
    async def _compile_entry(r: dict[str, Any]) -> dict[str, Any]:
        if not r.get("enabled", True):
            return {
                "id": r["id"],
                "priority": r["priority"],
                "enabled": False,
                "when": {"all": []},
                "then": {"decision": default["decision"], "reason": default["reason"]},
                "stop": False,
            }
        compiled = await compile_one(r["text"])
        return {
            "id": r["id"],
            "priority": r["priority"],
            "enabled": True,
            "when": compiled["when"],
            "then": compiled["then"],
            "stop": compiled["stop"],
        }

    compiled_rules = await asyncio.gather(*(_compile_entry(r) for r in rules))
    return {"version": version, "default": default, "rules": list(compiled_rules)}
