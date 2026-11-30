"""Nadi's read-back sentences and questions, in the caregiver's language (CONF-01, CONF-04).

Every spoken line is a template from data/phrases_{en,hi}.json filled by `fill`, which
replaces `{name}` slots in one pass and raises KeyError for a missing or an extra slot. There
is no str.format and no evaluation of OCR text: a brand such as "{parts}" is only ever a
value (threat T-02-08). The loader checks that both languages use identical slot names.

A doubtful field is passed in `omit` and never appears in the sentence (D-01).
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date

from app.calls.turns import Say
from app.refdata.loader import phrase
from app.rx.doubt import NONE_OF_THESE, Doubt, Option
from app.rx.extraction import facts, text_of
from app.rx.model import Ctx, Medicine, OptionOut
from app.schedule.engine import ring_at
from app.schedule.patterns import POSITION_MEALS, resolve_slots

_SLOT = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_NUMBER_TOKEN = re.compile(r"\d+(?:\.\d+)?")
_FORMS = ("tablet", "capsule")

_ASK = {
    "brand": "ask_brand",
    "strength": "ask_strength",
    "form": "ask_form",
    "pattern": "ask_pattern",
    "dose_count": "ask_dose",
    "food": "ask_food",
}

# Labels of closed-choice buttons that are not data. Hindi labels are authored by Claude and not
# native-reviewed (D-17), like the Hindi phrases. Option ids not listed fall back to the option's own label.
OPTION_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "correct": "Correct",
        "change": "Change",
        "undo": "Undo change",
        "keep": "Keep as written",
        "keep_unsupported": "Keep without reminders",
        "remove": "Remove",
        "keep_medicine": "Keep it",
        "brand": "Medicine",
        "strength": "Strength",
        "pattern": "Timing",
        "dose_count": "Dose",
        "food": "Food",
        "duration_days": "Duration",
        "duration:ongoing": "Ongoing",
    },
    "hi": {
        "correct": "सही है",
        "change": "बदलें",
        "undo": "बदलाव वापस लें",
        "keep": "जैसा लिखा है रखें",
        "keep_unsupported": "बिना रिमाइंडर के रखें",
        "remove": "हटाएं",
        "keep_medicine": "रखें",
        "brand": "दवा",
        "strength": "स्ट्रेंथ",
        "pattern": "समय",
        "dose_count": "मात्रा",
        "food": "खाना",
        "duration_days": "कितने दिन",
        "duration:ongoing": "चलता रहेगा",
        "brand:__none__": "इनमें से कोई नहीं",
        "food:AC": "खाने से पहले",
        "food:PC": "खाने के बाद",
        "food:none": "कोई निर्देश नहीं",
        "form:tablet": "गोली",
        "form:capsule": "कैप्सूल",
        "dose:0.5": "आधी",
    },
}
_DAYS_LABEL = {"en": "{n} days", "hi": "{n} दिन"}
_DAY_LABEL = {"en": "1 day", "hi": "1 दिन"}


def fill(template: str, **slots: object) -> str:
    """Replace each {name} with its slot value in one pass. KeyError for a missing or an extra slot."""
    names = set(_SLOT.findall(template))
    if names != set(slots):
        raise KeyError(f"template slots {sorted(names)} do not match given slots {sorted(slots)}")
    return _SLOT.sub(lambda match: str(slots[match.group(1)]), template)


def line(phrase_id: str, lang: str, ctx: Ctx, **slots: object) -> Say:
    return Say(text=fill(phrase(ctx.ref, lang, phrase_id), **slots), lang=lang, phrase_id=phrase_id)


def option_label(option_id: str, default: str, lang: str) -> str:
    labels = OPTION_LABELS.get(lang, OPTION_LABELS["en"])
    if option_id in labels:
        return labels[option_id]
    if option_id.startswith("duration:"):
        days = option_id.split(":", 1)[1]
        if days == "1":
            return _DAY_LABEL.get(lang, _DAY_LABEL["en"])
        return _DAYS_LABEL.get(lang, _DAYS_LABEL["en"]).format(n=days) if days.isdigit() else default
    return default


def localise(options: Iterable[Option], lang: str) -> list[OptionOut]:
    return [OptionOut(id=o.id, label=option_label(o.id, o.label, lang)) for o in options]


# The chat never shows shorthand (1-0-1, BD, OD ...) as a button: it asks in plain words and each chip carries one of
# the positional patterns (SOS for "only when needed"). Hindi labels are authored by Claude and not native-reviewed.
CHAT_TIMING: tuple[tuple[str, dict[str, str]], ...] = (
    ("1-0-0", {"en": "Morning", "hi": "सुबह"}),
    ("0-1-0", {"en": "Afternoon", "hi": "दोपहर"}),
    ("0-0-1", {"en": "Night", "hi": "रात"}),
    ("1-0-1", {"en": "Morning and night", "hi": "सुबह और रात"}),
    ("1-1-1", {"en": "3 times a day", "hi": "दिन में 3 बार"}),
    ("SOS", {"en": "Only when needed", "hi": "सिर्फ़ ज़रूरत पड़ने पर"}),
)
# What a code read from the prescription is called by the chip that means the same (the read value is offered first).
_CHAT_TIMING_OF = {"1-0-0": "1-0-0", "OD": "1-0-0", "0-1-0": "0-1-0", "0-0-1": "0-0-1", "HS": "0-0-1",
                   "1-0-1": "1-0-1", "BD": "1-0-1", "1-1-1": "1-1-1", "TDS": "1-1-1", "SOS": "SOS"}  # fmt: skip
CHAT_REMOVE_LABEL = {"en": "Remove this medicine", "hi": "इस दवा को हटाएं"}
CHAT_DURATION: tuple[tuple[str, dict[str, str]], ...] = (
    ("duration:5", {"en": "5 days", "hi": "5 दिन"}),
    ("duration:7", {"en": "1 week", "hi": "1 हफ़्ता"}),
    ("duration:30", {"en": "1 month", "hi": "1 महीना"}),
    ("duration:ongoing", {"en": "Until the doctor says stop", "hi": "डॉक्टर के रोकने तक"}),
)


def chat_timing_options(lang: str, *, lead: str | None = None, removable: bool = False) -> list[OptionOut]:
    """The plain-language timing chips; `lead` (a code read from the prescription) is listed first when a chip means it."""
    chosen = _CHAT_TIMING_OF.get((lead or "").strip().upper())
    rows = sorted(CHAT_TIMING, key=lambda row: row[0] != chosen)
    out = [OptionOut(id=f"pattern:{code}", label=names.get(lang, names["en"])) for code, names in rows]
    if removable:  # only a medicine that cannot be scheduled is offered for removal
        out.append(OptionOut(id="remove", label=CHAT_REMOVE_LABEL.get(lang, CHAT_REMOVE_LABEL["en"])))
    return out


def chat_duration_options(lang: str) -> list[OptionOut]:
    return [OptionOut(id=i, label=names.get(lang, names["en"])) for i, names in CHAT_DURATION]


def _join_or(labels: Sequence[str], lang: str, ctx: Ctx) -> str:
    if len(labels) <= 1:
        return "".join(labels)
    word = phrase(ctx.ref, lang, "rb_or")
    return f"{', '.join(labels[:-1])} {word} {labels[-1]}"


def _spoken_options(options: Iterable[OptionOut], lang: str, ctx: Ctx) -> str:
    """Option labels joined with 'or'; "None of these" is a button, never read aloud."""
    return _join_or([o.label for o in options if o.id != NONE_OF_THESE.id], lang, ctx)


def ask(field: str, options: Sequence[OptionOut], lang: str, ctx: Ctx) -> Say:
    """The closed-choice question for a field. The duration question names no options aloud (they are buttons)."""
    if field == "duration_days":
        return line("ask_duration", lang, ctx)
    return line(_ASK[field], lang, ctx, options=_spoken_options(options, lang, ctx))


def question(doubt: Doubt, med: Medicine, lang: str, ctx: Ctx) -> Say:
    return ask(doubt.field, localise(doubt.options, lang), lang, ctx)


def reask(options: Sequence[OptionOut], lang: str, ctx: Ctx) -> Say:
    return line("reask_choice", lang, ctx, options=_spoken_options(options, lang, ctx))


# -- the sentence ----------------------------------------------------------


def _without_numbers(label: str) -> str:
    return " ".join(word for word in label.split() if not _NUMBER_TOKEN.fullmatch(word))


def display_brand(med: Medicine, ctx: Ctx, *, omit_strength: bool = False) -> str:
    """The name to say: the matched brand, or the family name alone while the strength is in doubt.

    A matched family never speaks a number it is not sure of: with the strength omitted the
    family label loses its digits. An unmatched brand is said as written.
    """
    written = text_of(med.fields["brand"].value)
    if med.match_tier == "exact" and med.matched_family is not None:
        family = ctx.matcher.label(med.matched_family)
        if omit_strength:
            return _without_numbers(family) or family
        if med.matched_brand:
            return med.matched_brand
        strength = text_of(med.fields["strength"].value)
        return f"{_without_numbers(family)} {strength}".strip()
    return written


def _count_phrase(count: float, form: str, lang: str, ctx: Ctx) -> str:
    def ph(phrase_id: str) -> str:
        return phrase(ctx.ref, lang, phrase_id)

    if count == 1:
        return ph(f"rb_count_{form}_one")
    if count == 0.5 and form == "tablet":
        return ph("rb_count_half")
    if count in (2, 3, 4):
        number = ph(f"num_{int(count)}").lower()
    else:
        whole, half = divmod(count, 1)
        number = (str(int(whole)) if whole else "") + ("½" if half else "") or "0"
    return fill(ph(f"rb_count_{form}_many"), count=number)


def _join_and(parts: list[str], lang: str, ctx: Ctx) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {phrase(ctx.ref, lang, 'rb_and')} {parts[-1]}"


def join_and(parts: list[str], lang: str, ctx: Ctx) -> str:
    """"A, B and C" with the language's own 'and' (setup call and chat plan lines)."""
    return _join_and(parts, lang, ctx)


def _timing_parts(med: Medicine, lang: str, ctx: Ctx, omit: frozenset[str]) -> list[str]:
    f = facts(med, ctx)
    if "pattern" in omit:
        return []
    form = f.form if f.form in _FORMS else None
    count_ok = form is not None and "form" not in omit

    if f.pattern.status == "sos":
        parts: list[str] = []
        if count_ok and f.dose_count is not None and "dose_count" not in omit:
            parts.append(_count_phrase(f.dose_count, str(form), lang, ctx))
        parts.append(phrase(ctx.ref, lang, "rb_sos"))
        return parts

    if f.pattern.status != "ok":
        return []
    letter_code = any(count is None for _meal, count in f.pattern.slots)
    if letter_code and (f.dose_count is None or "dose_count" in omit):
        count_ok = False
    try:
        slots = resolve_slots(f.pattern, f.dose_count)
    except ValueError:
        slots = ()
        count_ok = False
    if not slots:
        return []
    whens = [phrase(ctx.ref, lang, f"rb_when_{meal}") for meal, _count in slots]
    if not count_ok:
        return [_join_and(whens, lang, ctx)]
    if len({count for _meal, count in slots}) == 1:
        return [_count_phrase(slots[0][1], str(form), lang, ctx), _join_and(whens, lang, ctx)]
    pairs = [f"{_count_phrase(count, str(form), lang, ctx)} {when}" for (_meal, count), when in zip(slots, whens, strict=True)]
    return [_join_and(pairs, lang, ctx)]


def sentence(med: Medicine, lang: str, ctx: Ctx, *, omit: Iterable[str] = (), ask: bool = False) -> Say | None:
    """One sentence for a medicine, without any field in `omit`, or None when nothing is left to say.

    ask=True ends it with "Is that correct?". Callers put every doubtful field in `omit`, so a
    doubtful value is never inside a sentence the caregiver can answer yes to (CONF-04).
    """
    omitted = frozenset(omit)
    f = facts(med, ctx)
    parts: list[str] = []
    if "brand" not in omitted:
        name = display_brand(med, ctx, omit_strength="strength" in omitted)
        if name:
            parts.append(name)
    parts.extend(_timing_parts(med, lang, ctx, omitted))
    if "food" not in omitted and f.food in ("AC", "PC"):
        parts.append(phrase(ctx.ref, lang, f"rb_food_{f.food}"))
    if "duration_days" not in omitted and not med.is_sos and med.unsupported_reason is None:
        duration = f.duration
        if duration == "ongoing":
            parts.append(phrase(ctx.ref, lang, "rb_ongoing"))
        elif duration == 1:
            parts.append(phrase(ctx.ref, lang, "rb_one_day"))
        elif isinstance(duration, int):
            parts.append(fill(phrase(ctx.ref, lang, "rb_days"), count=duration))
    if not parts:
        return None
    parts[0] = parts[0][:1].upper() + parts[0][1:]
    phrase_id = "rb_sentence_ask" if ask else "rb_sentence"
    return Say(text=fill(phrase(ctx.ref, lang, phrase_id), parts=", ".join(parts)), lang=lang, phrase_id=phrase_id)


# -- the summary's times, dates and caution ----------------------------------------
# The summary screen is English text (like the card labels); only Nadi's spoken lines are localised.

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MEAL_LABELS = {"breakfast": "Breakfast", "lunch": "Lunch", "dinner": "Dinner", "bedtime": "Bedtime"}
_PHASE_ORDER = {"before": 0, "after": 1, "at": 2}
SOS_TIMES_LINE = "When needed \u2014 no reminder"
NOT_SCHEDULED_LINE = "Not scheduled \u2014 no reminder"
ONGOING_LINE = "No end date (ongoing)"


def short_date(day: date) -> str:
    """28 Nov (no locale, no leading zero)."""
    return f"{day.day} {_MONTHS[day.month - 1]}"


def dates_line(start: date | None, end: date | None) -> str | None:
    """"from 28 Nov to 2 Dec", "No end date (ongoing)", or None when the medicine has no course dates (D-08, SCHED-04)."""
    if start is None:
        return None
    if end is None:
        return ONGOING_LINE
    if end == start:
        return f"on {short_date(start)} only"
    return f"from {short_date(start)} to {short_date(end)}"


def phase_label(phase: str) -> str:
    return {"before": "before food", "after": "after food", "at": "at bedtime"}[phase]


def when_label(meal: str, phase: str) -> str:
    return "at bedtime" if phase == "at" else f"{phase} {meal}"


def times_line(slots: Sequence[tuple[str, float]], food: str | None, meals: dict[str, str], day: date) -> str:
    """"08:30 after breakfast, 21:00 after dinner": the real ring time of each slot (D-07)."""
    parts = []
    for meal, _count in slots:
        ring = ring_at(day, meal, food, meals)
        parts.append(f"{ring.at:%H:%M} {when_label(meal, ring.phase)}")
    return ", ".join(parts)


def dose_groups(entries: Iterable[tuple[str, str, float, str]], meals: dict[str, str], day: date) -> list[dict]:
    """Group (medicine name, meal, count, food) rows per meal slot, each at its real ring time.

    Result: [{meal, meal_label, entries: [{time, phase, phase_label, names}]}] in meal order,
    and inside a meal in ring order (before, after, at).
    """
    by_meal: dict[str, dict[tuple[str, str], list[str]]] = {}
    for name, meal, _count, food in entries:
        ring = ring_at(day, meal, food if food in ("AC", "PC") else None, meals)
        names = by_meal.setdefault(meal, {}).setdefault((ring.phase, f"{ring.at:%H:%M}"), [])
        if name not in names:
            names.append(name)
    groups = []
    for meal in POSITION_MEALS:
        if meal not in by_meal:
            continue
        slots = sorted(by_meal[meal].items(), key=lambda item: (_PHASE_ORDER[item[0][0]], item[0][1]))
        groups.append(
            {
                "meal": meal,
                "meal_label": MEAL_LABELS[meal],
                "entries": [
                    {"time": clock, "phase": phase, "phase_label": phase_label(phase), "names": names}
                    for (phase, clock), names in slots
                ],
            }
        )
    return groups


def count_word(count: int, lang: str, ctx: Ctx) -> str:
    """Two, Three, Four from the phrase files; digits from five up (and for anything below two)."""
    if count in (2, 3, 4):
        return phrase(ctx.ref, lang, f"num_{count}")
    return str(count)


def dup_caution(ingredient: str, count: int, lang: str, ctx: Ctx) -> Say:
    """The one caution Nadi gives (CONF-07): the template filled with a count word and an ingredient, nothing else."""
    return line("dup_caution", lang, ctx, count=count_word(count, lang, ctx), ingredient=ingredient)
