"""The setup call script: agreement, meal times, the plain-words explanation and the plan (D-05 to D-07, CALL-02, CALL-03).

Everything here is pure: no clock, file, database or network. The call's state is one `SetupState`; `apply_choice`
returns the next state and the turn Nadi says. Every line comes from data/phrases_{en,hi}.json through
`readback.line` or `readback.fill`, so no model ever writes what the patient hears and an OCR brand is only ever a
slot value (T-02.1-03). Nothing is named before the patient's yes (T-02.1-02).

The plan told on the call is `machine.view(session, ctx)["summary"]`, the calculation `finalise_rows` saves, computed
with the meal times the patient just gave, so what is said is what is saved. No line here says reminders or calls
have started: dose calls ring from Phase 3, and the Yes line says only that the schedule is saved.
"""

import re
from dataclasses import replace
from typing import Any, Literal

from pydantic import BaseModel, Field

from app import debug_trace
from app.calls.doubt_match import match_option
from app.calls.spoken_time import MEAL_WINDOWS, parse_meal_time
from app.calls.turns import OptionOut, Say
from app.calls.yes_reading import says_yes
from app.rx.machine import InvalidInput, apply_input, next_turn, view
from app.rx.model import Ctx, Input, Medicine, Session
from app.rx.readback import display_brand, join_and, line, sentence
from app.rx.utterance import ParseCtx, normalise, parse

__all__ = [
    "D06_DEFAULTS",
    "InvalidInput",
    "MEALS",
    "MEAL_TIME_SCHEMA",
    "MEAL_TIME_SYSTEM",
    "SETUP_KIND",
    "SETUP_LABELS",
    "SetupState",
    "SetupTurn",
    "apply_choice",
    "apply_doubt_choice",
    "apply_doubt_text",
    "apply_text",
    "current_turn",
    "ctx_with_meals",
    "explain_lines",
    "has_call_doubts",
    "meal_options",
    "opening",
    "plan_line",
    "plan_message",
    "propose_time_turn",
]

SETUP_KIND = "setup"
MEALS: tuple[str, ...] = ("breakfast", "lunch", "dinner", "bedtime")
D06_DEFAULTS: dict[str, str] = {"breakfast": "08:00", "lunch": "13:00", "dinner": "20:00", "bedtime": "22:00"}
# Tap labels for the agreement and the plan question. Hindi is authored by Claude and not native-reviewed
# (like the Hindi phrases).
SETUP_LABELS: dict[str, dict[str, str]] = {
    "en": {"yes": "Yes", "no": "No", "not_now": "Not now"},
    "hi": {"yes": "हाँ", "no": "नहीं", "not_now": "अभी नहीं"},  # not native-reviewed
}
_ASK = {meal: f"setup_ask_{meal}" for meal in MEALS}
_STEP_OFFSETS = (-30, 0, 30)  # suggested times around the profile time, in minutes
_FALLBACK_OFFSETS = (30, 60, 90)  # when nothing after the previous meal is left
_LAST_MINUTE = 23 * 60 + 59

# "refused" stays in the Literal only so a SetupState stored before D-P6 still loads; nothing writes it any more.
Outcome = Literal["agreed", "refused", "not_now"]


class SetupState(BaseModel):
    """One setup call. `step` is where the call is; `meals` holds the times given so far ("HH:MM")."""

    prescription_id: str
    lang: str
    step: Literal["consent", "doubt", "meal", "plan", "done"] = "consent"
    meal_index: int = 0
    meals: dict[str, str] = Field(default_factory=dict)
    profile_meals: dict[str, str] = Field(default_factory=dict)
    unclear: int = 0
    pending_time: str | None = None  # a time the live model proposed for this meal; applied only on the patient's yes
    outcome: Outcome | None = None


class SetupTurn(BaseModel):
    say: list[Say]
    options: list[OptionOut] = Field(default_factory=list)
    ended: bool = False
    outcome: Outcome | None = None


# -- times -----------------------------------------------------------------------


def _minutes(hhmm: str) -> int:
    hours, _, minutes = hhmm.partition(":")
    return int(hours) * 60 + int(minutes)


def _hhmm(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def _spoken(hhmm: str) -> str:
    """7:30, 13:00: no leading zero."""
    return f"{int(hhmm[:2])}:{hhmm[3:]}"


def meal_options(state: SetupState) -> list[OptionOut]:
    """The suggested times for the meal being asked: ids `time:HH:MM`, labels `H:MM`.

    Built from the profile time, half an hour either side and the D-06 default, de-duplicated and sorted, and only
    strictly after the meal already given, so no meal is ever planned at or before the one before it.
    """
    meal = MEALS[state.meal_index]
    profile = state.profile_meals.get(meal) or D06_DEFAULTS[meal]
    base = _minutes(profile)
    candidates = {base + offset for offset in _STEP_OFFSETS} | {_minutes(D06_DEFAULTS[meal])}
    previous = _minutes(state.meals[MEALS[state.meal_index - 1]]) if state.meal_index > 0 else -1
    times = sorted(t for t in candidates if previous < t <= _LAST_MINUTE and t >= 0)
    if not times:
        times = sorted(t for t in (previous + offset for offset in _FALLBACK_OFFSETS) if t <= _LAST_MINUTE)
    if not times and previous < _LAST_MINUTE:
        times = [_LAST_MINUTE]  # last resort so the call can never dead-end late at night
    return [OptionOut(id=f"time:{_hhmm(t)}", label=_spoken(_hhmm(t))) for t in times]


def ctx_with_meals(state: SetupState, ctx: Ctx) -> Ctx:
    """The Ctx the plan is computed with: the meal times given on this call, not the profile's."""
    return replace(ctx, meals={**ctx.meals, **state.meals})


# -- the plan --------------------------------------------------------------------


def _groups(session: Session, ctx: Ctx) -> list[dict[str, Any]]:
    """The summary's groups (what finalise_rows will save), by call time."""
    summary = view(session, ctx)["summary"]
    if summary is None:
        raise ValueError("the setup call needs a prescription at its summary, with every medicine answered")
    return summary["groups"]


def _entries(groups: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    return [(group["meal"], entry) for group in groups for entry in group["entries"]]


def _when(meal: str, phase: str, lang: str, ctx: Ctx) -> str:
    if phase == "at":
        return line("setup_when_bedtime", lang, ctx).text
    noun = line(f"meal_{meal}", lang, ctx).text
    return line("setup_when_before" if phase == "before" else "setup_when_after", lang, ctx, meal=noun).text


def _kept(session: Session) -> list[Medicine]:
    return sorted((m for m in session.medicines if m.status != "removed"), key=lambda m: m.position)


def plan_line(state: SetupState, session: Session, ctx: Ctx) -> Say | None:
    """"I'll call you at 7:30 for Pan 40, before breakfast; at 8:30 for ...; and at 21:00 for ...", or None when no
    medicine rings."""
    lang = state.lang
    plan_ctx = ctx_with_meals(state, ctx)
    parts = [
        line(
            "setup_plan_part",
            lang,
            plan_ctx,
            time=_spoken(entry["time"]),
            names=join_and(entry["names"], lang, plan_ctx),
            when=_when(meal, entry["phase"], lang, plan_ctx),
        ).text
        for meal, entry in _entries(_groups(session, plan_ctx))
    ]
    if not parts:
        return None
    if len(parts) > 1:
        parts[-1] = f"{line('rb_and', lang, plan_ctx).text} {parts[-1]}"
    return line("setup_plan", lang, plan_ctx, parts="; ".join(parts))


def plan_message(session: Session, ctx: Ctx, patient_name: str) -> str:
    """The same plan as one chat message, one line per call time (D-08). `ctx.meals` must be the call's meal times."""
    lang = session.lang
    lines = [line("chat_plan_header", lang, ctx, patient=patient_name).text]
    for meal, entry in _entries(_groups(session, ctx)):
        lines.append(
            line(
                "chat_plan_line",
                lang,
                ctx,
                time=_spoken(entry["time"]),
                names=join_and(entry["names"], lang, ctx),
                when=_when(meal, entry["phase"], lang, ctx),
            ).text
        )
    for med in _kept(session):
        name = display_brand(med, ctx) or "Brand not read"
        if med.unsupported_reason is not None:
            lines.append(line("chat_plan_unsupported", lang, ctx, name=name).text)
        elif med.is_sos:
            lines.append(line("chat_plan_sos", lang, ctx, name=name).text)
    return "\n".join(lines)


# -- explaining each medicine ------------------------------------------------------


def _purpose(med: Medicine, lang: str, ctx: Ctx) -> Say:
    """A safe purpose from drugs.csv, or 'as advised by your doctor' (never an invented one).

    The purpose is told only for a medicine whose sensitivity is none. In Hindi it is the data/purposes_hi.json wording
    (not native-reviewed); a purpose with no Hindi wording is told as advised by the doctor.
    """
    row = ctx.ref.drugs_by_brand.get((med.matched_brand or "").lower())
    if row is not None and row.sensitivity == "none" and row.patient_purpose:
        wording = row.patient_purpose if lang == "en" else ctx.ref.purposes.get(row.patient_purpose)
        if wording:
            return line("setup_purpose", lang, ctx, purpose=wording)
    return line("setup_advised", lang, ctx)


def explain_lines(state: SetupState, session: Session, ctx: Ctx) -> list[Say]:
    """Each kept medicine in plain words: when, how many, before or after food, and why (D-07)."""
    lang = state.lang
    lines: list[Say] = []
    for med in _kept(session):
        if med.unsupported_reason is not None:
            brand = display_brand(med, ctx) or "Brand not read"
            lines.append(line("unsupported_line", lang, ctx, brand=brand))
            continue
        said = sentence(med, lang, ctx, omit={"duration_days"})
        if said is not None:
            lines.append(said)
        lines.append(_purpose(med, lang, ctx))
    return lines


# -- the call ---------------------------------------------------------------------


def _yes_no_options(lang: str) -> list[OptionOut]:
    labels = SETUP_LABELS.get(lang, SETUP_LABELS["en"])
    return [OptionOut(id=option_id, label=labels[option_id]) for option_id in ("yes", "no", "not_now")]


def opening(state: SetupState, ctx: Ctx) -> SetupTurn:
    """The first thing said: who is calling, that it is an automated assistant, and the question. No medicine is named."""
    return SetupTurn(say=[line("setup_open", state.lang, ctx)], options=_yes_no_options(state.lang))


def _meal_choices(state: SetupState) -> list[OptionOut]:
    """The taps at a meal question: the suggested times and, while a proposed time waits for the patient, that time and Yes."""
    options = meal_options(state)
    if state.pending_time is None:
        return options
    proposed = OptionOut(id=f"time:{state.pending_time}", label=_spoken(state.pending_time))
    yes = OptionOut(id="yes", label=SETUP_LABELS.get(state.lang, SETUP_LABELS["en"])["yes"])
    return [proposed, yes, *(option for option in options if option.id != proposed.id)]


def _ask_meal(state: SetupState, ctx: Ctx) -> SetupTurn:
    if state.pending_time is not None:
        say = [line("setup_heard_time", state.lang, ctx, time=_spoken(state.pending_time))]
    else:
        say = [line(_ASK[MEALS[state.meal_index]], state.lang, ctx)]
    return SetupTurn(say=say, options=_meal_choices(state))


# -- the prescription's open doubts, asked by voice (quick-call-doubts) ------------------


def has_call_doubts(session: Session | None) -> bool:
    """True when the prescription came from the patient's screen and still has a question the call must ask."""
    return session is not None and session.call_doubts and session.awaiting.kind not in ("summary", "done", "edit")


def _doubt_turn(session: Session, ctx: Ctx) -> SetupTurn:
    """The question the prescription session is waiting on, said as the rx machine words it, its options as the taps."""
    asked = next_turn(session, ctx)
    return SetupTurn(say=asked.say, options=list(session.awaiting.options))


def _after_doubts(state: SetupState, session: Session, lead: list[Say], ctx: Ctx) -> tuple[SetupState, SetupTurn]:
    """No doubt is left: the call goes on to the meal times (the plan gaps were already asked as doubts)."""
    new = state.model_copy(update={"step": "meal", "meal_index": 0, "unclear": 0, "pending_time": None})
    turn = _ask_meal(new, ctx)
    return new, turn.model_copy(update={"say": [*lead, *turn.say]})


def apply_doubt_choice(
    state: SetupState, option_id: str, session: Session, ctx: Ctx, *, source: str = "tap"
) -> tuple[SetupState, Session, SetupTurn]:
    """Answer the open doubt with one of its options, through the same reducer the chat's answer route uses.

    Returns the new call state, the new prescription session (the caller saves it with a version check) and the turn.
    Raises InvalidInput for an id the question did not offer.
    """
    if state.step != "doubt" or not has_call_doubts(session):
        raise InvalidInput("no doubt is being asked")
    aw = session.awaiting
    if option_id not in {option.id for option in aw.options}:
        raise InvalidInput(f"{option_id!r} is not one of the options")
    answered, rx_turn = apply_input(
        session, Input(type="choice", value=option_id, medicine_id=aw.medicine_id, source=source), ctx  # type: ignore[arg-type]
    )
    if not has_call_doubts(answered):
        new, turn = _after_doubts(state, answered, list(rx_turn.say), ctx)
        return new, answered, turn
    new = state.model_copy(update={"unclear": 0})
    return new, answered, SetupTurn(say=list(rx_turn.say), options=list(answered.awaiting.options))


def apply_doubt_text(
    state: SetupState, text: str, session: Session, ctx: Ctx
) -> tuple[SetupState, Session, SetupTurn]:
    """What the patient said at a doubt: an option only when the words plainly choose one (doubt_match), "stop calling me"
    is Not now, a repeat asks again, and anything else is unclear: asked once more, then the taps are pointed out. An
    unclear reply never picks an option and never changes the prescription."""
    if state.step != "doubt" or not has_call_doubts(session):
        raise InvalidInput("no doubt is being asked")
    said = text.strip() if isinstance(text, str) else ""
    if said and _says_stop(said, ctx):
        new, turn = _finish(state, "not_now", ctx)
        return new, session, turn
    if said and _meaning(said, ctx) == "repeat":
        return state, session, _doubt_turn(session, ctx)
    chosen = match_option(said, session.awaiting.options) if said else None
    if chosen is not None:
        return apply_doubt_choice(state, chosen, session, ctx, source="voice")
    new = state.model_copy(update={"unclear": state.unclear + 1})
    turn = _doubt_turn(session, ctx)
    if new.unclear >= 2:
        turn = turn.model_copy(update={"say": [*turn.say, line("setup_tap_doubt_hint", state.lang, ctx)]})
    return new, session, turn


def _plan_turn(state: SetupState, session: Session, ctx: Ctx) -> SetupTurn:
    lang = state.lang
    plan_ctx = ctx_with_meals(state, ctx)
    say = [line("setup_explain_intro", lang, plan_ctx), *explain_lines(state, session, plan_ctx)]
    planned = plan_line(state, session, ctx)
    if planned is not None:
        say.append(planned)
    for med in _kept(session):
        if med.is_sos and med.unsupported_reason is None:
            name = display_brand(med, plan_ctx) or "Brand not read"
            say.append(line("setup_sos", lang, plan_ctx, name=name))
    say.append(line("setup_ask_yes", lang, plan_ctx))
    return SetupTurn(say=say, options=_yes_no_options(lang))


def current_turn(state: SetupState, session: Session, ctx: Ctx) -> SetupTurn:
    """The current step asked again, without changing anything (a reload or a 'repeat')."""
    if state.step == "consent":
        return opening(state, ctx)
    if state.step == "doubt":
        return _doubt_turn(session, ctx)
    if state.step == "meal":
        return _ask_meal(state, ctx)
    if state.step == "plan":
        return _plan_turn(state, session, ctx)
    return SetupTurn(say=[], ended=True, outcome=state.outcome)


_OUTCOME_LINES: dict[str, tuple[Outcome, str]] = {
    "yes": ("agreed", "setup_agreed"),
    # D-P6: a No is Not now. The patient has no schedule yet, so no answer on this call may stop every call or alert the
    # caregiver; the "no" tap, a typed or spoken plain refusal and "stop calling me" all end the call as "not_now".
    "no": ("not_now", "setup_not_now"),
    "not_now": ("not_now", "setup_not_now"),
}


def _finish(state: SetupState, option_id: str, ctx: Ctx) -> tuple[SetupState, SetupTurn]:
    outcome, phrase_id = _OUTCOME_LINES[option_id]
    new = state.model_copy(update={"step": "done", "outcome": outcome, "unclear": 0})
    return new, SetupTurn(say=[line(phrase_id, state.lang, ctx)], ended=True, outcome=outcome)


def apply_choice(state: SetupState, option_id: str, session: Session, ctx: Ctx) -> tuple[SetupState, SetupTurn]:
    """Apply one tapped (or spoken-and-understood) option. Raises InvalidInput for an id this step did not offer.

    The agreement question only moves on with an explicit yes; no and not now both end the call as not now (D-P6: a
    No is "call me another time", it never stops calls). The plan question saves only on yes.
    """
    if state.step == "done":
        raise InvalidInput("the setup call has ended")
    if state.step in ("consent", "plan"):
        if option_id not in ("yes", "no", "not_now"):
            raise InvalidInput(f"{option_id!r} is not one of the options")
        if option_id != "yes" or state.step == "plan":
            return _finish(state, option_id, ctx)
        if has_call_doubts(session):
            new = state.model_copy(update={"step": "doubt", "unclear": 0})
            return new, _doubt_turn(session, ctx)
        new = state.model_copy(update={"step": "meal", "meal_index": 0, "unclear": 0})
        return new, _ask_meal(new, ctx)
    if state.step == "doubt":
        raise InvalidInput("use apply_doubt_choice at a doubt")
    # meal
    if option_id not in {option.id for option in _meal_choices(state)}:
        raise InvalidInput(f"{option_id!r} is not one of the options")
    if option_id == "yes":  # only offered while a proposed time waits: the patient's yes accepts it
        option_id = f"time:{state.pending_time}"
    return _set_meal(state, option_id.removeprefix("time:"), session, ctx)


def _set_meal(state: SetupState, hhmm: str, session: Session, ctx: Ctx) -> tuple[SetupState, SetupTurn]:
    """Record this meal's time and ask the next meal, or tell the plan after the last one."""
    meals = {**state.meals, MEALS[state.meal_index]: hhmm}
    if state.meal_index + 1 < len(MEALS):
        new = state.model_copy(
            update={"meals": meals, "meal_index": state.meal_index + 1, "unclear": 0, "pending_time": None}
        )
        return new, _ask_meal(new, ctx)
    new = state.model_copy(update={"meals": meals, "step": "plan", "unclear": 0, "pending_time": None})
    return new, _plan_turn(new, session, ctx)


# -- what the patient said (plan 02.1-06) ----------------------------------------------


# A reply is a plain refusal only when every word is a refusal word or a courtesy word and at least one is a refusal
# word: "no", "nahi", "no thanks", "mat karo". Any other reply that merely holds a negation ("no problem", "pata nahi",
# "I can't hear you", "nahi samjha") is unclear: a No ends the call without a schedule, so it is never guessed (CR-01, D-09).
# Since D-P6 a plain refusal selects Not now, not a stop.
_REFUSAL_WORDS = frozenset({"no", "nope", "nahi", "nahin", "nhi", "na", "mat", "नहीं", "नही", "ना", "मत"})
_REFUSAL_COURTESY = frozenset(
    {"thanks", "thank", "you", "please", "ji", "jee", "karo", "chahiye", "mujhe", "जी", "करो", "चाहिए", "मुझे"}
)


def _plain_refusal(spoken: list[str]) -> bool:
    words = {word.strip("-./") for word in spoken} - {""}  # "No." is a no
    return bool(words & _REFUSAL_WORDS) and words <= (_REFUSAL_WORDS | _REFUSAL_COURTESY)


# A full stop or ellipsis between two letters is a word break, not part of a word. Only the yes/no reading uses this; a
# meal time ("5 p.m.", "8.30") is read from the untouched text.
_STT_DOTS = re.compile(r"(?<=[^\s\d.…])[.…]+(?=[^\s\d.…])")


def _meaning(text: str, ctx: Ctx) -> str | None:
    """yes, no, not_now or repeat when the words plainly say so, else None (a "no" selects Not now in apply_choice, D-P6). Not now is checked before any no, and the
    parser reads a negation first, so "abhi nahi" and "theek nahi hai" are never a yes (D-09). Only a plain refusal is
    a no; a reply with a negation in it that is not one ("no problem", "I don't know") is None (CR-01)."""
    if not text:
        return None
    text = _STT_DOTS.sub(" ", text)  # "Haan.Haan" is two words
    spoken = [word for word in re.split(r"[\s\-]+", normalise(text)) if word]  # "haan-ji" is two words, as in the parser
    for phrase in ctx.ref.lexicon.get("later", ()):
        words = normalise(phrase).split()
        if words and any(spoken[i : i + len(words)] == words for i in range(len(spoken) - len(words) + 1)):
            return "not_now"
    if _plain_refusal(spoken):
        return "no"
    parsed = parse(text, ParseCtx(awaiting="summary", lexicon=ctx.ref.lexicon, intents=ctx.ref.intents))
    if parsed.intent == "repeat":
        return "repeat"
    # A yes-signal and no hedge or negation word: "Yes, you can. Haan." is a yes, "okay wait" and "haan lekin" are not (WR-01)
    return "yes" if says_yes(spoken, ctx.ref.lexicon, ctx.ref.intents) else None


def _says_stop(spoken: str, ctx: Ctx) -> bool:
    """True when the words hold an exact "stop calling me" phrase (both languages' intents "stop_calls", read at run time,
    never copied here). A token-run match like the "later" phrases: "band karo" and "stop calling me" match, "band" or
    "stop" alone do not. On the setup call a stop is Not now, never a stop: the patient has no schedule yet (D-P6)."""
    tokens = normalise(spoken).split()
    for intents in (ctx.ref.intents or {}).values():
        for phrase in intents.get("stop_calls", ()):
            words = normalise(phrase).split()
            if words and any(tokens[i : i + len(words)] == words for i in range(len(tokens) - len(words) + 1)):
                return True
    return False


def _ask_again(state: SetupState, ctx: Ctx) -> SetupTurn:
    """The current question once more, short: the opening, the meal question, or only 'Shall I save this plan?'."""
    if state.step == "consent":
        return opening(state, ctx)
    if state.step == "meal":
        return _ask_meal(state, ctx)
    if state.step == "doubt":
        raise InvalidInput("a doubt is asked again by apply_doubt_text")
    return SetupTurn(say=[line("setup_ask_yes", state.lang, ctx)], options=_yes_no_options(state.lang))


def _unclear(state: SetupState, ctx: Ctx, lead: Say | None = None) -> tuple[SetupState, SetupTurn]:
    """Nothing is decided: the question is asked again and the count of unclear replies goes up. From the second one
    on the taps are pointed out (D-09, CALL-10). An unclear reply never changes the step, a meal or the outcome."""
    new = state.model_copy(update={"unclear": state.unclear + 1})
    turn = _ask_again(new, ctx)
    if lead is not None:
        turn = turn.model_copy(update={"say": [lead]})
    if new.unclear >= 2:
        hint = "setup_tap_time_hint" if state.step == "meal" else "setup_tap_hint"
        turn = turn.model_copy(update={"say": [*turn.say, line(hint, state.lang, ctx)]})
    return new, turn


def apply_text(state: SetupState, text: str, session: Session, ctx: Ctx) -> tuple[SetupState, SetupTurn, bool]:
    """Apply what the patient said or typed: (new state, what Nadi says, whether the meal-time fallback may be asked).

    A "stop calling me" phrase at any question ends the call as Not now (D-P6). At the agreement and the plan question a
    yes is read from the words (not now first, a negation before any yes): a no, read only from a plain refusal, is Not
    now too, and a yes from at least one yes-signal and no hedge or negation word (yes_reading). An empty or unclear reply ("no problem", "pata
    nahi", "okay wait") is never a yes, a no or a not now. At a meal question the spoken time is read by
    parse_meal_time and must come after the meal before it; nothing else changes anything. The third value is True
    only for a meal answer that is not a yes, no or repeat and whose time the parser could not read (the live-only
    fallback may then propose one; it is never applied without the patient's yes).
    """
    if state.step == "done":
        raise InvalidInput("the setup call has ended")
    if state.step == "doubt":
        raise InvalidInput("use apply_doubt_text at a doubt")
    said = text.strip() if isinstance(text, str) else ""
    if said and _says_stop(said, ctx):  # at any question, a meal included: call another time, nothing is stopped (D-P6)
        new, turn = _finish(state, "not_now", ctx)
        return new, turn, False
    meaning = _meaning(said, ctx)
    if meaning == "repeat":
        return state, current_turn(state, session, ctx), False
    if state.step in ("consent", "plan"):
        if meaning in ("yes", "no", "not_now"):
            new, turn = apply_choice(state, meaning, session, ctx)
            return new, turn, False
        new, turn = _unclear(state, ctx)
        return new, turn, False
    # meal
    meal = MEALS[state.meal_index]
    # "Did you say 8:15?" - "haan": only now is it applied. A yes that also names a clock time ("haan, 9 baje") is that
    # time, not the proposed one: filler is allowed in a yes now, so the words must not hide a different time.
    if meaning == "yes" and state.pending_time is not None and parse_meal_time(said, meal, ctx.ref.lexicon) is None:
        new, turn = _set_meal(state, state.pending_time, session, ctx)
        return new, turn, False
    state = state.model_copy(update={"pending_time": None})  # anything but a yes drops a proposed time
    why: list[str] = []
    found = parse_meal_time(said, meal, ctx.ref.lexicon, why) if said else None
    debug_trace.trace("setup_meal", step=state.step, meal=meal, transcript=said, parsed=found, meaning=meaning,
                      rejected=None if found else (why[-1] if why else "no_words"))
    if found is None:
        new, turn = _unclear(state, ctx)
        return new, turn, bool(said) and meaning is None
    if state.meal_index > 0 and _minutes(found) <= _minutes(state.meals[MEALS[state.meal_index - 1]]):
        again = line("setup_meal_again", state.lang, ctx, meal=line(f"meal_{meal}", state.lang, ctx).text)
        new, turn = _unclear(state, ctx, lead=again)
        return new, turn, False
    new, turn = _set_meal(state, found, session, ctx)
    return new, turn, False


# -- the live-only meal-time fallback (D-10) -------------------------------------------

MEAL_TIME_SYSTEM = (
    "You read one clock time from what a person said about when they usually have one meal. "
    "Reply only with JSON matching the schema. "
    "time: the time on the 24-hour clock as HH:MM for the named meal, or null when no single clock time is clear. "
    "Never guess a time the person did not say or clearly imply. "
    "Personal details in the text have been replaced by placeholders such as <NAME>; ignore them."
)
MEAL_TIME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "time": {"anyOf": [{"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"}, {"type": "null"}]},
    },
    "required": ["time"],
    "additionalProperties": False,
}
_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def propose_time_turn(state: SetupState, proposal: Any, ctx: Ctx) -> tuple[SetupState, SetupTurn] | None:
    """The model's answer as a question: 'Did you say 8:15?', or None when it is not a usable time.

    The answer is untrusted: a dict with exactly the key `time`, a string HH:MM, inside this meal's window and after
    the meal before it. Nothing is applied here: the time waits in `pending_time` until the patient says yes or taps it.
    """
    if state.step != "meal" or not isinstance(proposal, dict) or set(proposal) != {"time"}:
        return None
    value = proposal["time"]
    if not isinstance(value, str) or _HHMM.fullmatch(value) is None:
        return None
    minutes = _minutes(value)
    meal = MEALS[state.meal_index]
    if not any(start <= minutes <= end for start, end in MEAL_WINDOWS[meal]):
        return None
    if state.meal_index > 0 and minutes <= _minutes(state.meals[MEALS[state.meal_index - 1]]):
        return None
    new = state.model_copy(update={"pending_time": value, "unclear": 0})
    return new, _ask_meal(new, ctx)
