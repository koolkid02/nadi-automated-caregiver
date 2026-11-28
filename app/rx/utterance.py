"""Understand a typed or spoken setup answer without a model: the deterministic parser (CONF-02, CONF-03, CONF-06).

`parse(text, ctx)` turns what the caregiver said into one `Parsed`. It is pure (no I/O, no clock) and reads the
word lists of data/lexicon.json and data/intents_{en,hi}.json, always both languages whatever the profile language
is, because Hindi speakers code-mix and speech-to-text returns Latin script for English words.

The order of the rules is the safety design (threat T-02-18):

1. Normalise with a Unicode-category filter (letters, marks and numbers are kept). A `\\w` filter deletes the
   Devanagari vowel signs and turns "नहीं" into "नह", so every Hindi no would silently fail.
2. Negation first. "theek nahi hai", "ji nahi" and "not 650" are a no, never a yes and never a set. A pure yes
   needs a yes word and no negation.
3. The correction grammar (at a read-back): a number, a time of day, a food phrase or a duration, each read back
   and confirmed by the reducer afterwards. "500, not 650" means 500: an English negation directly before a number
   rejects it, a Hindi negation directly after a number rejects it, and only then does the current value decide.
4. At a closed choice only one of the options can be chosen, by its tap id, its label, a number, a number word, an
   ordinal or its meaning. A bare yes, anything outside the options and anything unknown never chooses.
5. Otherwise `unclear`. An unknown spelling is never guessed.

Hindi word lists are author-written and not native-reviewed.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

__all__ = ["Parsed", "ParseCtx", "normalise", "numbers", "parse"]

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_CHANDRABINDU = "ँ"
_ANUSVARA = "ं"
_KEPT_PUNCTUATION = frozenset("-./")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_DIGIT_EDGE = re.compile(r"(?<=\d)(?=[^\d\s\-./])|(?<=[^\d\s\-./])(?=\d)")
_HALF_AFTER_DIGIT = re.compile(r"(\d)\s*½")
_STRENGTH_UNITS = frozenset({"mg", "mcg", "ml", "g"})
_DEFAULT_BEFORE = ("no", "not")
_DEFAULT_AFTER = ("nahi", "nahin", "नहीं", "नही", "galat", "गलत", "wrong", "incorrect", "mat")
_MAX_TEXT = 400
_PATTERN_OF_MEALS = {
    ("breakfast",): "1-0-0",
    ("lunch",): "0-1-0",
    ("dinner",): "0-0-1",
    ("breakfast", "dinner"): "1-0-1",
    ("breakfast", "lunch", "dinner"): "1-1-1",
    ("bedtime",): "HS",
}
_MEAL_ORDER = ("breakfast", "lunch", "dinner", "bedtime")
_FIELD_PREFIX = {
    "strength": "strength",
    "dose_count": "dose",
    "duration_days": "duration",
    "food": "food",
    "form": "form",
    "pattern": "pattern",
}


@dataclass(frozen=True)
class Parsed:
    """What a typed or spoken answer means.

    intent: yes, no, repeat, remove, keep, change, choose, set, add_slot, remove_slot, set_slots, duration,
    ambiguous or unclear. `field` and `value` say what is set (strength "500", dose_count 0.5, food "PC",
    duration_days 5 or "ongoing", slots as a tuple of meals); `option_id` is the option a "choose" picks.
    """

    intent: str
    field: str | None = None
    value: Any = None
    option_id: str | None = None


@dataclass(frozen=True)
class ParseCtx:
    """What is being asked: the kind of question, the closed options, the current values and the word lists.

    awaiting is the reducer's Awaiting kind ("confirm", "field", "duration", "change_field", "brand_free", ...).
    options are (id, label) pairs. current holds the medicine's current values (strength, pattern, ...).
    """

    awaiting: str
    lexicon: dict[str, Any]
    intents: dict[str, dict[str, list[str]]]
    field: str | None = None
    reason: str | None = None
    options: tuple[tuple[str, str], ...] = ()
    current: dict[str, Any] = dc_field(default_factory=dict)


UNCLEAR = Parsed("unclear")


# -- normalising and tokens ---------------------------------------------------------


def normalise(text: str) -> str:
    """Lower-case, Devanagari digits to ASCII, chandrabindu to anusvara; keep letters, marks, numbers, - . / and spaces.

    A Unicode-category filter, never a `\\w` regex (which deletes Devanagari vowel signs).
    """
    text = _HALF_AFTER_DIGIT.sub(r"\1.5", text).replace("½", " 0.5 ")
    text = unicodedata.normalize("NFKC", text).casefold().translate(_DEVANAGARI_DIGITS).replace(_CHANDRABINDU, _ANUSVARA)
    kept = "".join(
        ch if unicodedata.category(ch)[0] in "LMN" or ch in _KEPT_PUNCTUATION or ch.isspace() else " " for ch in text
    )
    kept = _DIGIT_EDGE.sub(" ", kept)
    return re.sub(r"\s+", " ", kept).strip()


def _tokens(text: str) -> list[str]:
    """Normalised words; a hyphen separates words ("Pan-D" is "pan d"), and edge punctuation is dropped."""
    words = (word.strip("-./") for word in re.split(r"[\s\-]+", normalise(text)))
    return [word for word in words if word]


def _number_value(token: str) -> int | float | None:
    if _NUMBER.fullmatch(token):
        value = float(token)
        return int(value) if value.is_integer() else value
    if token == "1/2":
        return 0.5
    return None


# -- the compiled word lists --------------------------------------------------------


@dataclass(frozen=True)
class _Lex:
    words: dict[str, tuple[int, str]]  # number word -> (value, class: u unit, t teen, ten tens, f Hindi whole word)
    hundred: frozenset[str]
    and_words: frozenset[str]
    phrases: tuple[tuple[tuple[str, ...], str, Any], ...]  # (tokens, category, value), longest first
    before: frozenset[str]  # English negations that reject the number after them
    after: frozenset[str]  # Hindi negations that reject the number before them
    gap: frozenset[str]  # small words that may sit between a negation and what it rejects ("not at night")


_CACHE: dict[tuple[int, int], tuple[Any, Any, _Lex]] = {}


def _compile(lexicon: dict[str, Any], intents: dict[str, dict[str, list[str]]] | None = None) -> _Lex:
    key = (id(lexicon), id(intents))
    cached = _CACHE.get(key)
    if cached is not None and cached[0] is lexicon and cached[1] is intents:
        return cached[2]

    words: dict[str, tuple[int, str]] = {}
    for group, table in lexicon["numbers"].items():
        for word, value in table.items():
            if group == "en":
                klass = "u" if value < 10 else "t" if value < 20 else "ten"
            else:
                klass = "u" if value < 10 else "f"
            for token in _tokens(word):
                words.setdefault(token, (value, klass))

    entries: list[tuple[tuple[str, ...], str, Any]] = []

    def add(category: str, value: Any, phrases: Sequence[str]) -> None:
        for phrase in phrases:
            tokens = tuple(_tokens(phrase))
            if tokens and (tokens, category, value) not in entries:
                entries.append((tokens, category, value))

    add("neg", None, lexicon["negation"])
    add("yes", None, lexicon["yes"])
    add("ongoing", None, lexicon["ongoing"])
    add("also", None, lexicon["also"])
    add("only", None, lexicon["only"])
    add("unitw", None, lexicon.get("units", ()))
    add("stop", None, lexicon.get("stop", ()))
    for meal, phrases in lexicon["slots"].items():
        add("slot", meal, phrases)
    for code, phrases in lexicon["food"].items():
        add("food", code, phrases)
    for days, phrases in lexicon["duration_units"].items():
        add("unit", int(days), phrases)
    for name, phrases in lexicon["forms"].items():
        add("form", name, phrases)
    for amount, phrases in lexicon["half"].items():
        add("half", float(amount), phrases)
    for position, phrases in lexicon["ordinals"].items():
        add("ordinal", int(position), phrases)
    for lang in (intents or {}).values():
        add("yes", None, lang.get("yes", ()))
        add("neg", "phrase", lang.get("no", ()))
        add("ongoing", None, lang.get("ongoing", ()))
        add("remove", None, lang.get("remove", ()))
        add("keep", None, lang.get("keep", ()))
        add("change", None, lang.get("change", ()))
        add("repeat", None, lang.get("repeat", ()))
    entries.sort(key=lambda entry: -len(entry[0]))

    compiled = _Lex(
        words=words,
        hundred=frozenset(t for word in lexicon["hundred"] for t in _tokens(word)),
        and_words=frozenset(t for word in lexicon.get("connectors", ()) if word == "and" for t in _tokens(word)),
        phrases=tuple(entries),
        before=frozenset(t for word in lexicon.get("negation_before", _DEFAULT_BEFORE) for t in _tokens(word)),
        after=frozenset(t for word in lexicon.get("negation_after", _DEFAULT_AFTER) for t in _tokens(word)),
        gap=frozenset(t for word in lexicon.get("gap", ()) for t in _tokens(word)),
    )
    _CACHE[key] = (lexicon, intents, compiled)
    return compiled


# -- numbers ---------------------------------------------------------------------


def _number_at(tokens: Sequence[str], start: int, lx: _Lex) -> tuple[int | float, int] | None:
    """The number that starts at `start` and the index after it: digits, number words, "paanch sau", "six hundred and fifty"."""
    count = len(tokens)
    token = tokens[start]
    digits = _number_value(token)
    if digits is not None:
        end = start + 1
        if isinstance(digits, int) and digits < 100 and end < count and tokens[end] in lx.hundred:
            return digits * 100, end + 1
        return digits, end
    if token in lx.hundred:
        current, last, end = 100, "h", start + 1
    elif token in lx.words:
        (current, last), end = lx.words[token], start + 1
    else:
        return None
    while end < count:
        probe = end
        if tokens[probe] in lx.and_words and last == "h" and probe + 1 < count and tokens[probe + 1] in lx.words:
            probe += 1
        word = tokens[probe]
        if word in lx.hundred:
            if last in ("u", "t", "ten", "f") and current < 100:
                current, last, end = current * 100, "h", probe + 1
                continue
            break
        if word in lx.words:
            value, klass = lx.words[word]
            if last == "h" and current % 100 == 0 and 0 < value < 100:
                current, last, end = current + value, klass, probe + 1
                continue
            if last == "ten" and 0 < value < 10:
                current, last, end = current + value, "x", probe + 1
                continue
        break
    return current, end


def _numbers_in(tokens: list[str], lx: _Lex) -> list[tuple[int | float, tuple[int, int]]]:
    found: list[tuple[int | float, tuple[int, int]]] = []
    index = 0
    while index < len(tokens):
        run = _number_at(tokens, index, lx)
        if run is None:
            index += 1
            continue
        found.append((run[0], (index, run[1])))
        index = run[1]
    return found


def numbers(tokens: Sequence[str], lexicon: dict[str, Any]) -> list[tuple[int | float, tuple[int, int]]]:
    """Every number in the tokens as (value, (first token, token after the last)): digits, English and Hindi words.

    "paanch sau" is 500 and "chhe sau pachaas" is 650. Digits always win over words.
    """
    return _numbers_in(list(tokens), _compile(lexicon))


# -- annotating the tokens ------------------------------------------------------------


@dataclass(frozen=True)
class _Hit:
    category: str  # num, neg, yes, slot, food, unit, unitw, ongoing, also, only, form, half, ordinal, stop, remove, keep, change, repeat
    value: Any
    start: int
    end: int  # exclusive


class _Ann:
    def __init__(self, tokens: list[str], lx: _Lex) -> None:
        self.tokens = tokens
        self.lx = lx
        claimed = [False] * len(tokens)
        hits: list[_Hit] = []

        def claim(category: str, value: Any, start: int, end: int) -> None:
            hits.append(_Hit(category, value, start, end))
            claimed[start:end] = [True] * (end - start)

        def scan(phrases: Sequence[tuple[tuple[str, ...], str, Any]]) -> None:
            for phrase, category, value in phrases:
                size = len(phrase)
                for start in range(len(tokens) - size + 1):
                    if not any(claimed[start : start + size]) and tuple(tokens[start : start + size]) == phrase:
                        claim(category, value, start, start + size)

        # Phrases of several words first ("hata do" is remove, not the number 2), then the numbers, then single words.
        scan([entry for entry in lx.phrases if len(entry[0]) > 1])
        for value, (start, end) in _numbers_in(tokens, lx):
            if not any(claimed[start:end]):
                claim("num", value, start, end)
        scan([entry for entry in lx.phrases if len(entry[0]) == 1])
        hits.sort(key=lambda hit: hit.start)
        self.hits = hits
        self.category_at: dict[int, str] = {}
        for hit in hits:
            for index in range(hit.start, hit.end):
                self.category_at[index] = hit.category

    def of(self, *categories: str) -> list[_Hit]:
        return [hit for hit in self.hits if hit.category in categories]

    def hit_at(self, index: int, *categories: str) -> _Hit | None:
        for hit in self.hits:
            if hit.start == index and (not categories or hit.category in categories):
                return hit
        return None

    def rejected(self, start: int, end: int) -> bool:
        """True when a negation rejects the thing in [start, end): an English one right before it, or a Hindi one right
        after it (one unit word such as mg or wala may sit in between)."""
        for neg in self.of("neg"):
            word = self.tokens[neg.start]
            if neg.end - neg.start != 1:
                continue
            if word in self.lx.before and (neg.end == start or (neg.end + 1 == start and self._is_gap(neg.end))):
                return True
            if word in self.lx.after and (neg.start == end or (neg.start == end + 1 and self._is_gap(end))):
                return True
        return False

    def _is_gap(self, index: int) -> bool:
        return self.category_at.get(index) in ("unit", "unitw", "form") or self.tokens[index] in self.lx.gap


@dataclass(frozen=True)
class _Item:
    field: str | None  # strength, dose_count, duration_days, food; None for a bare number
    value: Any
    start: int
    end: int
    rejected: bool


def _items(ann: _Ann) -> list[_Item]:
    """The values a sentence offers: numbers (with the unit after them), halves, ongoing and food phrases."""
    items: list[_Item] = []
    for hit in ann.hits:
        field_name: str | None = None
        value: Any = hit.value
        end = hit.end
        if hit.category == "num":
            after = ann.hit_at(hit.end)
            if after is not None and after.category == "unit":
                field_name, value, end = "duration_days", hit.value * after.value, after.end
            elif after is not None and after.category == "form":
                field_name, end = "dose_count", after.end
            elif after is not None and after.category == "unitw" and ann.tokens[after.start] in _STRENGTH_UNITS:
                field_name, end = "strength", after.end
        elif hit.category == "half":
            field_name = "dose_count"
        elif hit.category == "ongoing":
            field_name, value = "duration_days", "ongoing"
        elif hit.category == "food":
            field_name = "food"
        else:
            continue
        items.append(_Item(field_name, value, hit.start, end, ann.rejected(hit.start, end)))
    return items


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _current_numbers(value: Any) -> set[float]:
    if value is None:
        return set()
    return {float(match) for match in _NUMBER.findall(str(value))}


def _resolve(items: list[_Item], field_name: str, current: set[float], negated: bool) -> tuple[str, Any]:
    """("value", v) | ("rejected", None) | ("ambiguous", None) | ("none", None) for the items of one field."""
    live = [item for item in items if not item.rejected]
    rejected = [item for item in items if item.rejected]
    if not live:
        return ("rejected", None) if rejected else ("none", None)
    values: list[Any] = []
    for item in live:
        if item.value not in values:
            values.append(item.value)
    if len(values) == 1:
        value = values[0]
        if field_name == "strength" and negated and not rejected and _as_float(value) in current:
            return "rejected", None  # "theek nahi hai 650" with 650 as it is now: a no, never a set
        return "value", value
    if field_name == "strength" and negated and current:
        # No adjacency decided it: the number equal to the current value is the wrong one.
        right = [value for value in values if _as_float(value) not in current]
        if len(right) == 1 and len(right) < len(values):
            return "value", right[0]
    return "ambiguous", None


def _clean(value: Any) -> Any:
    number = _as_float(value)
    if number is not None and number.is_integer():
        return int(number)
    return value


def _to_parsed(field_name: str, value: Any) -> Parsed:
    if field_name == "strength":
        return Parsed("set", "strength", str(_clean(value)))
    if field_name == "dose_count":
        return Parsed("set", "dose_count", float(value))
    if field_name == "food":
        return Parsed("set", "food", value)
    number = _as_float(value)
    if value == "ongoing":
        return Parsed("duration", "duration_days", "ongoing")
    if number is None or not number.is_integer() or number < 1:
        return UNCLEAR
    return Parsed("duration", "duration_days", int(number))


# -- time of day ------------------------------------------------------------------


def _near(ann: _Ann, slot: _Hit, words: list[_Hit]) -> bool:
    """A slot word within two tokens of one of the given words (either side)."""
    return any(abs(slot.start - word.end) <= 2 or abs(word.start - slot.end) <= 2 for word in words)


def _slot_op(ann: _Ann, ctx: ParseCtx) -> tuple[str, Parsed | None]:
    """("op", Parsed) | ("rejected", None) | ("none", None) | ("unclear", None) for the times of day in a sentence."""
    slots = ann.of("slot")
    if not slots:
        return "none", None
    live = [slot for slot in slots if not ann.rejected(slot.start, slot.end)]
    if not live:
        return "rejected", None
    removers = ann.of("remove", "stop")
    onlys = ann.of("only")
    also = ann.of("also")
    removed = {slot.value for slot in live if removers and _near(ann, slot, removers)}
    if onlys:
        kept = [slot for slot in live if _near(ann, slot, onlys)] or [slot for slot in live if slot.value not in removed]
        meals = [slot.value for slot in kept if slot.value not in removed]
        return ("op", Parsed("set_slots", "slots", _ordered(meals))) if meals else ("unclear", None)
    if removers:
        meals = [slot.value for slot in live if slot.value in removed] or [slot.value for slot in live]
        return "op", Parsed("remove_slot", "slots", _ordered(meals))
    meals = [slot.value for slot in live]
    if also:
        return "op", Parsed("add_slot", "slots", _ordered(meals))
    if ctx.field == "pattern" or len(set(meals)) >= 2:
        return "op", Parsed("set_slots", "slots", _ordered(meals))
    return "unclear", None  # "morning" alone at a read-back: add it or make it the only time? Never guessed.


def _ordered(meals: list[str]) -> tuple[str, ...]:
    return tuple(meal for meal in _MEAL_ORDER if meal in meals)


# -- plain words (yes, no, repeat, remove, change) ----------------------------------------


def _words_intent(ann: _Ann, *, at_confirm: bool) -> Parsed:
    if ann.of("neg"):
        return Parsed("no")  # negation first: "theek nahi hai" is a no
    if at_confirm and ann.of("remove"):
        return Parsed("remove")
    if at_confirm and ann.of("change"):
        return Parsed("change")
    if ann.of("repeat"):
        return Parsed("repeat")
    if ann.of("yes"):
        return Parsed("yes")
    return UNCLEAR


# -- a read-back: corrections ------------------------------------------------------------


def _parse_confirm(ann: _Ann, ctx: ParseCtx) -> Parsed:
    current = _current_numbers(ctx.current.get("strength"))
    negated = bool(ann.of("neg"))
    by_field: dict[str, list[_Item]] = {}
    stray_rejected = stray = False
    for item in _items(ann):
        name = item.field
        if name is None:
            number = _as_float(item.value)
            if number is not None and number >= 10:
                name = "strength"
            else:
                stray = True
                stray_rejected = stray_rejected or item.rejected
                continue
        by_field.setdefault(name, []).append(item)

    ops: list[Parsed] = []
    rejected = stray_rejected
    for name, items in by_field.items():
        status, value = _resolve(items, name, current, negated)
        if status == "value":
            ops.append(_to_parsed(name, value))
        elif status == "ambiguous":
            ops.append(Parsed("ambiguous", name))
        elif status == "rejected":
            rejected = True
    slot_status, slot_parsed = _slot_op(ann, ctx)
    if slot_status == "op" and slot_parsed is not None:
        ops.append(slot_parsed)
    elif slot_status == "rejected":
        rejected = True
    elif slot_status == "unclear" and not ops:
        return UNCLEAR

    if len(ops) > 1:
        return UNCLEAR  # one change at a time
    if ops:
        return ops[0]
    if rejected:
        return Parsed("no")
    if stray and not negated:
        return UNCLEAR  # a small number with no unit could be a dose or a duration: never guessed
    return _words_intent(ann, at_confirm=True)


# -- a closed choice -----------------------------------------------------------------


def _choose(ctx: ParseCtx, prefix: str, value: Any) -> Parsed:
    """The option of this kind whose value is `value`, else unclear (an answer outside the options)."""
    wanted_number = _as_float(value)
    for option_id, _label in ctx.options:
        kind, _, tail = option_id.partition(":")
        if kind != prefix:
            continue
        tail = tail.removeprefix("other:")
        option_number = _as_float(tail)
        if wanted_number is not None and option_number is not None:
            same = wanted_number == option_number
        else:
            same = tail.casefold() == str(value).casefold()
        if same:
            return Parsed("choose", ctx.field, tail, option_id)
    return UNCLEAR


def _numeric_label(label_tokens: list[str]) -> bool:
    """A label that is just a number ("650", "½"); "1-0-1" and "5 days" are labels like any other."""
    return len(label_tokens) == 1 and _number_value(label_tokens[0]) is not None


def _find_run(tokens: list[str], needle: list[str]) -> int | None:
    for start in range(len(tokens) - len(needle) + 1):
        if tokens[start : start + len(needle)] == needle:
            return start
    return None


def _label_choice(ann: _Ann, ctx: ParseCtx) -> Parsed | None:
    """The option whose label the sentence contains (longest label wins); None when none does."""
    found: list[tuple[int, str, int]] = []  # (label token count, option id, start)
    for option_id, label in ctx.options:
        label_tokens = _tokens(label)
        if not label_tokens or _numeric_label(label_tokens):
            continue
        start = _find_run(ann.tokens, label_tokens)
        if start is not None:
            found.append((len(label_tokens), option_id, start))
    if not found:
        return None
    best = max(size for size, _id, _start in found)
    top = [entry for entry in found if entry[0] == best]
    if len(top) > 1:
        return Parsed("ambiguous", ctx.field)
    size, option_id, start = top[0]
    if ann.rejected(start, start + size):
        return Parsed("no")
    return Parsed("choose", ctx.field, option_id.partition(":")[2] or option_id, option_id)


def _keyword_choice(ann: _Ann, ctx: ParseCtx) -> Parsed | None:
    """"remove" and "keep" (in either language) pick the option with that id; a lone word that begins one label picks it."""
    ids = {option_id for option_id, _label in ctx.options}
    for category, option_id in (("remove", "remove"), ("keep", "keep")):
        for hit in ann.of(category):
            if option_id in ids:
                if ann.rejected(hit.start, hit.end):
                    return Parsed("no")
                return Parsed("choose", ctx.field, option_id, option_id)
    if len(ann.tokens) == 1 and len(ann.tokens[0]) >= 3:
        firsts = []
        for option_id, label in ctx.options:
            label_tokens = _tokens(label)
            if label_tokens and not _numeric_label(label_tokens) and label_tokens[0] == ann.tokens[0]:
                firsts.append(option_id)
        if len(firsts) == 1:
            return Parsed("choose", ctx.field, firsts[0].partition(":")[2] or firsts[0], firsts[0])
    return None


def _ordinal_choice(ann: _Ann, ctx: ParseCtx) -> Parsed | None:
    for hit in ann.of("ordinal"):
        if ann.rejected(hit.start, hit.end):
            return Parsed("no")
        if 1 <= hit.value <= len(ctx.options):
            option_id = ctx.options[hit.value - 1][0]
            return Parsed("choose", ctx.field, option_id.partition(":")[2] or option_id, option_id)
        return UNCLEAR
    # "2" picks the second option when no option label is itself a number.
    if not any(_numeric_label(_tokens(label)) or any(ch.isdigit() for ch in label) for _id, label in ctx.options):
        found = ann.of("num")
        if len(found) == 1 and isinstance(found[0].value, int) and 1 <= found[0].value <= len(ctx.options):
            if ann.rejected(found[0].start, found[0].end):
                return Parsed("no")
            option_id = ctx.options[found[0].value - 1][0]
            return Parsed("choose", ctx.field, option_id.partition(":")[2] or option_id, option_id)
    return None


def _semantic_choice(ann: _Ann, ctx: ParseCtx) -> Parsed | None:
    """Pick by meaning for the fields whose values are numbers, foods or forms; None when the sentence says nothing about it."""
    name = ctx.field
    if name not in _FIELD_PREFIX:
        return None
    negated = bool(ann.of("neg"))
    items = _items(ann)
    if name == "strength":
        mine = [item for item in items if item.field in (None, "strength") and _as_float(item.value) is not None]
    elif name == "dose_count":
        mine = [item for item in items if item.field in (None, "dose_count") and _as_float(item.value) is not None]
    elif name == "duration_days":
        mine = [item for item in items if item.field in (None, "duration_days")]
    elif name == "food":
        mine = [item for item in items if item.field == "food"]
    elif name == "form":
        forms = ann.of("form")
        if not forms:
            return None
        found = {hit.value for hit in forms}
        if len(found) != 1 or any(ann.rejected(hit.start, hit.end) for hit in forms):
            return Parsed("no") if any(ann.rejected(hit.start, hit.end) for hit in forms) else Parsed("ambiguous", name)
        chosen = _choose(ctx, "form", next(iter(found)))
        return chosen if chosen.intent == "choose" else None
    else:  # pattern: the label was tried first; now the times of day
        status, parsed = _slot_op(ann, ctx)
        if status == "rejected":
            return Parsed("no")
        if status == "op" and parsed is not None and parsed.intent == "set_slots":
            code = _PATTERN_OF_MEALS.get(tuple(parsed.value))
            return _choose(ctx, "pattern", code) if code else UNCLEAR
        return UNCLEAR if status in ("op", "unclear") else None
    if not mine:
        return None
    status, value = _resolve(mine, name, _current_numbers(ctx.current.get("strength")), negated)
    if status == "rejected":
        return Parsed("no")
    if status == "ambiguous":
        return Parsed("ambiguous", name)
    if name == "duration_days" and value != "ongoing":
        number = _as_float(value)
        if number is None or not number.is_integer():
            return UNCLEAR
        value = int(number)
    chosen = _choose(ctx, _FIELD_PREFIX[name], value)
    # A number that is not one of the options chooses nothing; "the first one" still can (the "one" is no strength).
    return chosen if chosen.intent == "choose" else None


def _parse_closed(ann: _Ann, ctx: ParseCtx) -> Parsed:
    if ctx.field == "pattern":
        label = _label_choice(ann, ctx)
        if label is not None:
            return label
    semantic = _semantic_choice(ann, ctx)
    if semantic is not None:
        return semantic
    for step in (_label_choice, _keyword_choice, _ordinal_choice):
        found = step(ann, ctx)
        if found is not None:
            return found
    return _words_intent(ann, at_confirm=False)


# -- the entry point ---------------------------------------------------------------------


def parse(text: str, ctx: ParseCtx) -> Parsed:
    """The meaning of one answer given what Nadi is asking (deterministic; the LLM fallback runs after this)."""
    if not isinstance(text, str):
        return UNCLEAR
    lx = _compile(ctx.lexicon, ctx.intents)
    tokens = _tokens(text[:_MAX_TEXT])
    if not tokens:
        return UNCLEAR
    ann = _Ann(tokens, lx)
    if ctx.awaiting == "confirm" and ctx.reason != "unsupported":
        return _parse_confirm(ann, ctx)
    if ctx.awaiting in ("summary", "done", "edit"):
        return _words_intent(ann, at_confirm=False)
    return _parse_closed(ann, ctx)
