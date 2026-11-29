"""What the patient's thread says about the plan and about each call (plan 03.1-02, D-05, D-06). Pure: no DB, network or clock.

The plan bubble is built from the saved schedule, so it states what will ring. A summary line is a fixed template from
data/phrases_{en,hi}.json filled with the call time and the medicine names of the call's own dose slot: a medicine name is
a slot value and never part of a template, and nothing the patient said is ever an input here. "you took" is written for
a taken outcome only (CALL-10). The Hindi lines are authored by Claude and not native-reviewed.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.calls.dose import DoseItem, items_for_group
from app.clock import IST
from app.refdata.loader import ReferenceData, phrase
from app.rx.readback import fill
from app.rx.store import med_specs
from app.schedule.engine import upcoming

_PARTS = ("morning", "afternoon", "evening", "night")
_MISSED = ("no_answer", "declined", "abandoned")
_DOSE_LINES = {"not_eaten": "app_sum_not_eaten", "warning": "app_sum_warning", "stopped": "app_sum_stopped"}
_NAMED_DOSE_LINES = {"taken": "app_sum_taken", "not_yet": "app_sum_not_yet"}


@dataclass(frozen=True)
class GroupView:
    """One call time of the plan: when it rings (aware), which meal and phase, and the medicines as they were said."""

    at: datetime
    meal: str
    phase: str
    items: tuple[DoseItem, ...]


def upcoming_groups(
    rows: list[dict[str, Any]], meals: dict[str, str], now: datetime, limit: int = 24
) -> list[GroupView]:
    """The next ring groups of the saved medicines, as views (SOS and unsupported medicines have no ring)."""
    rows_by_id = {str(row["id"]): row for row in rows}
    groups = upcoming(med_specs(rows), meals, now, limit=limit)
    return [GroupView(g.at, g.meal, g.phase, tuple(items_for_group(g, rows_by_id))) for g in groups]


def _minutes(at: datetime) -> int:
    local = at.astimezone(IST)
    minutes = local.hour * 60 + local.minute
    return minutes + 1440 if local.hour < 5 else minutes  # a 00:30 bedtime call comes last


def daily_plan(groups: list[GroupView]) -> list[GroupView]:
    """One day of a list that repeats across days: the first group per (meal, phase), by time of day."""
    first: dict[tuple[str, str], GroupView] = {}
    for group in groups:
        first.setdefault((group.meal, group.phase), group)
    return sorted(first.values(), key=lambda g: _minutes(g.at))


def part_of_day(at: datetime) -> str:
    hour = at.astimezone(IST).hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 21:
        return "evening"
    return "night"


def time_label(at: datetime) -> str:
    """"7:30 AM": the IST clock in twelve hours (Latin AM and PM in every language)."""
    local = at.astimezone(IST)
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def when_text(meal: str, phase: str, lang: str, ref: ReferenceData) -> str:
    """"before breakfast", "after dinner", "at bedtime" (the wording of app/calls/dose.py _when, copied)."""
    if phase == "at":
        return phrase(ref, lang, "setup_when_bedtime")
    noun = phrase(ref, lang, f"meal_{meal}")
    return fill(phrase(ref, lang, "setup_when_before" if phase == "before" else "setup_when_after"), meal=noun)


def names_text(names: list[str], lang: str, ref: ReferenceData) -> str:
    """"A", "A and B", "A, B and C" with the language's own 'and'."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} {phrase(ref, lang, 'rb_and')} {names[-1]}"


def special_names(rows: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """(SOS names, unsupported names): the matched brand else the brand; an SOS row first, then an unsupported non-SOS row."""
    sos, unsupported = [], []
    for row in rows:
        name = row["matched_brand"] or row["brand"]
        if row["is_sos"]:
            sos.append(name)
        elif row["unsupported_reason"] is not None:
            unsupported.append(name)
    return sos, unsupported


def plan_message(
    groups: list[GroupView], sos: list[str], unsupported: list[str], lang: str, ref: ReferenceData
) -> str:
    """The plan as one bubble: a heading, then each part of the day that has a call and one line per call time."""
    lines = [phrase(ref, lang, "chat_ui_plan_header")]
    for part in _PARTS:
        part_groups = [g for g in groups if part_of_day(g.at) == part]
        if not part_groups:
            continue
        lines.append(phrase(ref, lang, f"chat_ui_part_{part}"))
        for group in part_groups:
            lines.append(
                fill(
                    phrase(ref, lang, "chat_plan_line"),
                    time=time_label(group.at),
                    names=names_text([item.name for item in group.items], lang, ref),
                    when=when_text(group.meal, group.phase, lang, ref),
                )
            )
    lines.extend(fill(phrase(ref, lang, "chat_plan_sos"), name=name) for name in sos)
    lines.extend(fill(phrase(ref, lang, "chat_plan_unsupported"), name=name) for name in unsupported)
    if not groups and not sos and not unsupported:
        lines.append(phrase(ref, lang, "app_plan_none"))
    return "\n".join(lines)


def invite_text(example: str, lang: str, ref: ReferenceData) -> str:
    return fill(phrase(ref, lang, "app_invite"), example=example)


def summary_text(kind: str, outcome: str, at: datetime, names: list[str], lang: str, ref: ReferenceData) -> str | None:
    """One line saying what a call recorded, or None for a setup call that agreed (the saved-plan line reports it)."""
    time = time_label(at)
    if kind == "setup":
        if outcome == "agreed":
            return None
        if outcome == "not_now":
            phrase_id = "app_sum_setup_not_now"
        elif outcome == "setup_failed":
            phrase_id = "app_sum_setup_failed"
        elif outcome in _MISSED:
            phrase_id = "app_sum_missed_plain"
        else:
            phrase_id = "app_sum_other"
        return fill(phrase(ref, lang, phrase_id), time=time)
    if outcome in _NAMED_DOSE_LINES and names:
        return fill(phrase(ref, lang, _NAMED_DOSE_LINES[outcome]), time=time, names=names_text(names, lang, ref))
    if outcome in _DOSE_LINES:
        return fill(phrase(ref, lang, _DOSE_LINES[outcome]), time=time)
    if outcome in _MISSED and names:
        return fill(phrase(ref, lang, "app_sum_missed"), time=time, names=names_text(names, lang, ref))
    if outcome in _MISSED:
        return fill(phrase(ref, lang, "app_sum_missed_plain"), time=time)
    return fill(phrase(ref, lang, "app_sum_other"), time=time)
