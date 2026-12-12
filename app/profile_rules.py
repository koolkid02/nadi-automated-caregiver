"""Pure profile-safety rules: allergies, conditions and diet against medicines and meal reports.

A small, sourced DEMO list (data/profile_rules.json), not medical advice. Everything here is deterministic: no network,
no LLM, no clock. check_medicines and check_meal_text return flags for the caregiver; they never diagnose, never say a
medicine or food is safe, and an empty list only means no demo rule matched. Unknown profile text matches nothing.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.rx.utterance import normalise

RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "profile_rules.json"
_LANGS = ("en", "hi", "hinglish")
_PLURALS = ("s", "es")


@dataclass(frozen=True)
class Flag:
    kind: str  # drug_allergy | condition_drug | condition_food
    severity: str  # "warning" | "info"
    rule_id: str
    subject: str  # the medicine brand or the meal-text term that matched
    message_en: str
    message_hi: str
    source: str


def load_rules(path: Path | None = None) -> list[dict[str, Any]]:
    """Read the rules file; the only I/O in this module, kept out of the check functions."""
    data = json.loads((path or RULES_PATH).read_text(encoding="utf-8"))
    return list(data["rules"])


def _rule_list(rules: Any) -> list[dict[str, Any]]:
    if isinstance(rules, dict):
        return list(rules.get("rules", []))
    return list(rules or [])


def _tokens(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    norm = normalise(text)
    out: list[str] = []
    cur: list[str] = []
    for ch in norm:
        if unicodedata.category(ch)[0] in "LMN":
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def _tok_eq(token: str, term: str) -> bool:
    return token == term or any(token == term + p for p in _PLURALS)


def _find(text_tokens: list[str], term: str) -> bool:
    """True when the term's tokens appear contiguously, as whole words (a plural s/es is allowed on the last word)."""
    want = _tokens(term)
    if not want or len(want) > len(text_tokens):
        return False
    n = len(want)
    for i in range(len(text_tokens) - n + 1):
        window = text_tokens[i : i + n]
        if all(window[j] == want[j] for j in range(n - 1)) and _tok_eq(window[-1], want[-1]):
            return True
    return False


def _first_hit(text_tokens: list[str], terms: dict[str, list[str]]) -> str | None:
    for lang in _LANGS:
        for term in terms.get(lang, []):
            if _find(text_tokens, term):
                return term
    return None


def _profile_items(profile: Any, key: str) -> list[list[str]]:
    values = (profile or {}).get(key) or []
    if isinstance(values, str):
        values = [values]
    return [t for t in (_tokens(v) for v in values) if t]


def _triggered(profile: Any, rule: dict[str, Any]) -> bool:
    keys = {"drug_allergy": ("allergies",), "condition_drug": ("conditions",)}.get(
        rule.get("kind", ""), ("conditions", "diet", "allergies")
    )
    for key in keys:
        for toks in _profile_items(profile, key):
            if _first_hit(toks, rule.get("trigger", {})):
                return True
    return False


def _flag(rule: dict[str, Any], subject: str) -> Flag:
    return Flag(
        kind=rule["kind"],
        severity=rule.get("severity", "info"),
        rule_id=rule["id"],
        subject=subject,
        message_en=rule["message_en"],
        message_hi=rule["message_hi"],
        source=rule["source"],
    )


def _medicine_text(med: Any) -> tuple[str, list[str]]:
    if not isinstance(med, dict):
        return "", []
    parts: list[str] = []
    for key in ("brand", "matched_brand"):
        if isinstance(med.get(key), str):
            parts.append(med[key])
    generics = med.get("generic_ingredients") or []
    if isinstance(generics, str):
        generics = [generics]
    parts.extend(g for g in generics if isinstance(g, str))
    label = med.get("matched_brand") or med.get("brand") or ""
    return (label if isinstance(label, str) else ""), _tokens(" , ".join(parts))


def check_medicines(profile: Any, medicines: Any, rules: Any) -> list[Flag]:
    """Flags for medicines that a drug_allergy or condition_drug rule matches against the profile."""
    active = [r for r in _rule_list(rules) if r.get("kind") in ("drug_allergy", "condition_drug") and _triggered(profile, r)]
    flags: list[Flag] = []
    seen: set[tuple[str, str]] = set()
    for med in medicines or []:
        label, toks = _medicine_text(med)
        if not toks:
            continue
        for rule in active:
            hit = _first_hit(toks, rule.get("match", {}))
            if hit and (rule["id"], label or hit) not in seen:
                seen.add((rule["id"], label or hit))
                flags.append(_flag(rule, label or hit))
    return flags


def check_meal_text(profile: Any, text: Any, rules: Any) -> list[Flag]:
    """Flags for foods in a meal report that a condition_food rule matches against the profile."""
    toks = _tokens(text)
    if not toks:
        return []
    flags: list[Flag] = []
    for rule in _rule_list(rules):
        if rule.get("kind") != "condition_food" or not _triggered(profile, rule):
            continue
        hit = _first_hit(toks, rule.get("match", {}))
        if hit:
            flags.append(_flag(rule, hit))
    return flags
