"""Closed-world brand matcher over drugs.csv (RX-04).

A brand as written on a prescription (or said by a caregiver) is matched to the list Nadi
knows, or flagged "I can't find that name". It is never guessed: only a plain
`fuzz.ratio` score on normalised base names decides, because the weighted and partial
scorers rate a subset name ("Pan" inside "Pan-D") near 100 (PITFALLS P3).

Tiers:
    exact  ratio 100 on the base name and at least EXACT_MARGIN over the runner-up
    near   ratio >= NEAR_AT, or a short margin at 100, or metaphone-equal with ratio >= PHONETIC_AT
    none   anything else; no suggestion is offered

Rows that share a base name form a family (Dolo 500 and Dolo 650 are the family "dolo").
Phonetics only generate candidates; equality never promotes a match above `near`.
"""

import re
import unicodedata
from dataclasses import dataclass

import jellyfish
from rapidfuzz import fuzz, process

from app.refdata.loader import Drug, ReferenceData

EXACT_MARGIN = 8
NEAR_AT = 80
PHONETIC_AT = 70
CANDIDATE_WINDOW = 10
MAX_CANDIDATES = 3

UNITS = frozenset(
    {"tab", "tabs", "tablet", "tablets", "t", "cap", "caps", "capsule", "capsules", "mg", "mcg", "g", "ml", "iu"}
)
NUMBER_WORDS = frozenset(
    {
        "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
        "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
        "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
        "hundred", "thousand",
    }
)  # fmt: skip

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_BOUNDARY = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_STRAY_DOT = re.compile(r"(?<!\d)\.|\.(?!\d)")


def _is_number(token: str) -> bool:
    return _NUMBER.fullmatch(token) is not None


def _numbers_in(text: str) -> tuple[str, ...]:
    return tuple(_NUMBER.findall(text))


def normalise_brand(text: str) -> tuple[str, tuple[str, ...]]:
    """Split written brand text into (base name, number tokens).

    "Tab. Dolo650" -> ("dolo", ("650",)); "Pan-D" -> ("pan d", ()); "pan forty" -> ("pan", ()).
    Units and English number words are dropped; decimals such as 12.5 are kept whole.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = _BOUNDARY.sub(" ", folded)
    folded = _STRAY_DOT.sub(" ", folded)
    cleaned = "".join(
        ch if (ch.isalnum() or ch == "." or unicodedata.category(ch).startswith("M")) else " " for ch in folded
    )
    tokens = [t for t in cleaned.split() if t not in UNITS and t not in NUMBER_WORDS]
    base = " ".join(t for t in tokens if not _is_number(t))
    return base, tuple(t for t in tokens if _is_number(t))


def _numeric_order(label: str) -> tuple[float, str]:
    try:
        return float(label), label
    except ValueError:
        return float("inf"), label


@dataclass(frozen=True)
class Match:
    tier: str  # "exact" | "near" | "none"
    query: str  # the base name that was scored
    family: str | None  # family key, set only for an exact match
    label: str  # display label of the family, "" when not exact
    rows: tuple[Drug, ...]  # the family's rows, empty when not exact
    strengths: tuple[str, ...]  # the family's strength labels, sorted numerically
    drug: Drug | None  # the resolved row, None when the family needs a strength
    candidates: tuple[str, ...]  # near: family keys, best first (at most 3)
    sound_alike: tuple[str, ...]  # exact: partner family keys from sound_alike.csv
    score: float
    margin: float


class BrandMatcher:
    def __init__(self, ref: ReferenceData) -> None:
        families: dict[str, list[Drug]] = {}
        row_key: dict[str, str] = {}
        for drug in ref.drugs:
            key = normalise_brand(drug.brand)[0]
            families.setdefault(key, []).append(drug)
            row_key[drug.brand.strip().lower()] = key
        self._families = {key: tuple(rows) for key, rows in families.items()}
        self._keys = tuple(self._families)
        self._codes = {key: jellyfish.metaphone(key.replace(" ", "")) for key in self._keys}
        partners: dict[str, list[str]] = {key: [] for key in self._keys}
        for pair in ref.sound_alike:
            a = row_key[pair.brand_a.strip().lower()]
            b = row_key[pair.brand_b.strip().lower()]
            if a == b:
                continue
            if b not in partners[a]:
                partners[a].append(b)
            if a not in partners[b]:
                partners[b].append(a)
        self._partners = {key: tuple(values) for key, values in partners.items()}

    @property
    def keys(self) -> tuple[str, ...]:
        return self._keys

    @staticmethod
    def strength_label(drug: Drug) -> str:
        """First number in the brand, else the first number in the strength column."""
        for text in (drug.brand, drug.strength):
            numbers = _numbers_in(unicodedata.normalize("NFKC", text))
            if numbers:
                return numbers[0]
        return drug.strength.strip()

    def family(self, key: str) -> tuple[Drug, ...]:
        return self._families[key]

    def label(self, key: str) -> str:
        rows = self._families[key]
        if len(rows) == 1:
            return rows[0].brand
        words = [w for w in rows[0].brand.split() if not _is_number(w)]
        return " ".join(words)

    def strengths(self, key: str) -> tuple[str, ...]:
        labels = {self.strength_label(row) for row in self._families[key]}
        return tuple(sorted(labels, key=_numeric_order))

    def resolve(self, key: str, strength_label: str) -> Drug | None:
        for row in self._families[key]:
            if self.strength_label(row) == strength_label:
                return row
        return None

    def partners(self, key: str) -> tuple[str, ...]:
        return self._partners.get(key, ())

    def match(self, brand_text: str, strength_text: str | None = None) -> Match:
        base, written = normalise_brand(brand_text)
        if strength_text:
            written = written + normalise_brand(strength_text)[1]
        top = process.extract(base, self._keys, scorer=fuzz.ratio, limit=5) if base else []
        if not top:
            return self._none(base, 0.0, 0.0)
        best, runner = float(top[0][1]), (float(top[1][1]) if len(top) > 1 else 0.0)
        margin = best - runner
        if best == 100 and margin >= EXACT_MARGIN:
            return self._exact(base, top[0][0], written, best, margin)
        candidates = self._near_candidates(base)
        if candidates:
            return Match("near", base, None, "", (), (), None, candidates, (), best, margin)
        return self._none(base, best, margin)

    def _near_candidates(self, base: str) -> tuple[str, ...]:
        code = jellyfish.metaphone(base.replace(" ", ""))
        eligible: list[tuple[str, float]] = []
        for key in self._keys:
            score = float(fuzz.ratio(base, key))
            phonetic = bool(code) and code == self._codes[key]
            if score >= NEAR_AT or (phonetic and score >= PHONETIC_AT):
                eligible.append((key, score))
        if not eligible:
            return ()
        eligible.sort(key=lambda item: -item[1])
        top_score = eligible[0][1]
        within = [key for key, score in eligible if top_score - score <= CANDIDATE_WINDOW]
        return tuple(within[:MAX_CANDIDATES])

    def _exact(self, base: str, key: str, written: tuple[str, ...], score: float, margin: float) -> Match:
        rows = self._families[key]
        if len(rows) == 1:
            drug: Drug | None = rows[0]
        else:
            hits = [row for row in rows if self.strength_label(row) in written]
            drug = hits[0] if len(hits) == 1 else None
        return Match(
            tier="exact",
            query=base,
            family=key,
            label=self.label(key),
            rows=rows,
            strengths=self.strengths(key),
            drug=drug,
            candidates=(),
            sound_alike=self._partners.get(key, ()),
            score=score,
            margin=margin,
        )

    @staticmethod
    def _none(base: str, score: float, margin: float) -> Match:
        return Match("none", base, None, "", (), (), None, (), (), score, margin)
