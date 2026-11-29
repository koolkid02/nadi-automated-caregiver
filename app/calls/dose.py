"""The dose call's script (plan 03-01): what Nadi says at a dose time and which taps it offers. Pure: no clock, DB or network.

Mirror of app/calls/setup.py. Every line is a fixed template from data/phrases_{en,hi}.json filled with slot values only
(D-01): a medicine name is a slot value, never part of a template (threat T-03-06), and the LLM never writes what the
patient hears. The Hindi tap labels and lines are authored by Claude and not native-reviewed.
"""

from typing import Any

from pydantic import BaseModel

from app.calls.turns import OptionOut, Say
from app.refdata.loader import ReferenceData, phrase
from app.rx import readback
from app.schedule.engine import RingGroup

DOSE_KIND = "dose"
DOSE_OPTIONS = ("taken", "not_yet")

# Tap labels as a code constant, like SETUP_LABELS. Hindi is not native-reviewed.
DOSE_LABELS = {
    "en": {"taken": "Taken", "not_yet": "Not yet"},
    "hi": {"taken": "ले ली", "not_yet": "अभी नहीं"},
}


class DoseItem(BaseModel):
    """One medicine of a ring group as it was said at the first ring (snapshot, so a later edit cannot change it)."""

    name: str
    count: float
    form: str | None = None
    food: str | None = None  # AC | PC | None, snapshotted for plan 03-05 (whether an after-food group asks about a meal)
    matched_brand: str | None = None  # snapshotted for plan 03-05 ("which one?" names the brand, generic and purpose)


def items_for_group(group: RingGroup, rows_by_id: dict[str, dict[str, Any]]) -> list[DoseItem]:
    """The medicines due in one ring group. The name is the matched brand, else the brand as written (as app/api/schedule.py)."""
    items = []
    for med_id, count in group.items:
        row = rows_by_id[str(med_id)]
        items.append(
            DoseItem(
                name=row["matched_brand"] or row["brand"],
                count=float(count),
                form=row["form"],
                food=row["food"],
                matched_brand=row["matched_brand"],
            )
        )
    return items


def options(lang: str) -> list[OptionOut]:
    labels = DOSE_LABELS.get(lang, DOSE_LABELS["en"])
    return [OptionOut(id=option_id, label=labels[option_id]) for option_id in DOSE_OPTIONS]


def slot_label(meal: str, phase: str) -> str:
    """"after dinner" / "at bedtime": the label stored on the call and shown in the call log."""
    return readback.when_label(meal, phase)


def _ph(ref: ReferenceData, lang: str, phrase_id: str) -> str:
    return phrase(ref, lang, phrase_id)


def _say(ref: ReferenceData, lang: str, phrase_id: str, **slots: object) -> Say:
    text = readback.fill(_ph(ref, lang, phrase_id), **slots)
    return Say(text=text, lang=lang, phrase_id=phrase_id)


def _when(meal: str, phase: str, lang: str, ref: ReferenceData) -> str:
    """The wording of setup._when ("before breakfast", "after dinner", "at bedtime"), copied rather than imported."""
    if phase == "at":
        return _ph(ref, lang, "setup_when_bedtime")
    noun = _ph(ref, lang, f"meal_{meal}")
    template = _ph(ref, lang, "setup_when_before" if phase == "before" else "setup_when_after")
    return readback.fill(template, meal=noun)


def _count(count: float, form: str | None, lang: str, ref: ReferenceData) -> str:
    """"one tablet", "half a tablet", "two capsules", "5 tablets": readback._count_phrase with phrase() (no Ctx).

    Only tablets and capsules ring, so any other form uses the tablet wording.
    """
    kind = form if form == "capsule" else "tablet"
    if count == 1:
        return _ph(ref, lang, f"rb_count_{kind}_one")
    if count == 0.5 and kind == "tablet":
        return _ph(ref, lang, "rb_count_half")
    if count in (2, 3, 4):
        number = _ph(ref, lang, f"num_{int(count)}").lower()
    else:
        whole, half = divmod(count, 1)
        number = (str(int(whole)) if whole else "") + ("½" if half else "") or "0"
    return readback.fill(_ph(ref, lang, f"rb_count_{kind}_many"), count=number)


def _join_and(parts: list[str], lang: str, ref: ReferenceData) -> str:
    """"A, B and C" with the language's own 'and' (readback.join_and wants a Ctx, so a private copy of its three lines)."""
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {_ph(ref, lang, 'rb_and')} {parts[-1]}"


def items_text(items: list[DoseItem], lang: str, ref: ReferenceData) -> str:
    """"Dolo 650, one tablet" lines joined with the language's 'and'."""
    lines = [
        readback.fill(_ph(ref, lang, "dose_item"), name=item.name, count=_count(item.count, item.form, lang, ref))
        for item in items
    ]
    return _join_and(lines, lang, ref)


def opening(items: list[DoseItem], meal: str, phase: str, attempt: int, lang: str, ref: ReferenceData) -> list[Say]:
    """The medicine question: dose_open on the first call, dose_recall_open on the re-call (D-01, D-03)."""
    phrase_id = "dose_open" if attempt == 1 else "dose_recall_open"
    return [
        _say(
            ref,
            lang,
            phrase_id,
            items=items_text(items, lang, ref),
            when=_when(meal, phase, lang, ref),
        )
    ]


def closing(option_id: str, attempt: int, lang: str, ref: ReferenceData) -> list[Say]:
    """What Nadi says as the call ends: Thank you after Taken, the re-call promise or the final goodbye after Not yet."""
    if option_id == "taken":
        return [_say(ref, lang, "dose_taken")]
    return [_say(ref, lang, "dose_not_yet" if attempt == 1 else "dose_not_yet_final")]
