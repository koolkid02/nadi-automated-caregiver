"""Every line Nadi says on the scripted path through the three samples (decision D-06, VOICE-01).

A no-key judge hears committed Bulbul audio only for text it has a file for. The setup
flow speaks medicine read-backs built from the sample fixtures, so this module walks
each sample with the same rule the tests and the smoke script use and collects the exact
text of every `Say`. `scripts/pregen_audio.py` renders that set once, with the developer's
key; the keys it writes are the keys the app looks up, because the text is identical.

Pure: no network, no clock, no database. A line that needs a slot filled (a medicine name,
a count) is already filled here, so the audio is specific to the sample.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from app.clock import IST
from app.refdata.loader import get_reference_data
from app.rx.machine import Ctx, apply_input, new_session, start
from app.rx.matcher import BrandMatcher
from app.rx.model import Input, RxTurn
from app.samples import SAMPLES, load_fixture, normalize_fixture

__all__ = ["DEMO_NOW", "demo_lines", "scripted_choice"]

# A fixed Saturday afternoon, so "today", "tomorrow" and the dose dates in the lines never drift.
DEMO_NOW = datetime(2026, 11, 28, 15, 0, tzinfo=IST)
DEMO_MEALS = {"breakfast": "08:00", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"}  # the profile defaults
_STEP_LIMIT = 60


def scripted_choice(awaiting: Any, medicine: Any) -> Input:
    """The answer the scripted walk gives: Correct at a read-back (Keep at the unsupported question), the option
    equal to the value as read at a field (else the first option), the first option at a duration, Keep at an
    unmatched name.

    `awaiting` is the turn's Awaiting (or its dict form); `medicine` is the medicine card (a dict with
    `fields`) for a field question, and is ignored otherwise.
    """
    aw = awaiting if isinstance(awaiting, dict) else awaiting.model_dump()
    ids = [o["id"] for o in aw["options"]]
    kind = aw["kind"]
    if kind == "confirm":
        value = "correct" if "correct" in ids else "keep"
    elif kind == "brand_free":
        value = "keep"
    else:
        value = ids[0]
        if kind == "field" and medicine is not None:
            as_read = medicine["fields"][aw["field"]]["value"]
            for option_id in ids:
                if as_read is not None and option_id.partition(":")[2] == str(as_read):
                    value = option_id
                    break
    return Input(type="choice", value=value, medicine_id=aw["medicine_id"], source="tap")


def _walk(turn: RxTurn, session: Any, ctx: Ctx) -> list[str]:
    lines = [say.text for say in turn.say]
    for _ in range(_STEP_LIMIT):
        if turn.status == "summary":
            return lines
        aw = turn.awaiting
        card = None
        if aw.kind == "field":
            card = next(m for m in turn.view["medicines"] if m["id"] == aw.medicine_id)
        session, turn = apply_input(session, scripted_choice(aw, card), ctx)
        lines.extend(say.text for say in turn.say)
    raise RuntimeError("the scripted walk never reached the summary")


def demo_lines(data_dir: Path | str, lang: str) -> list[str]:
    """Every distinct line spoken on the scripted path through printed, neat and messy, in speaking order."""
    ref = get_reference_data(data_dir)
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=DEMO_NOW, meals=dict(DEMO_MEALS))
    seen: dict[str, None] = {}
    for sample_id, _label in SAMPLES:
        fixture = load_fixture(data_dir, sample_id)
        if fixture is None:
            continue
        sample = normalize_fixture(fixture, sample_id)
        if sample.status != "ok" or sample.provenance is None:
            continue
        session = new_session(
            prescription_id=f"demo-{sample_id}",
            lang=lang,
            source="sample",
            sample_id=sample_id,
            provenance_kind="recorded" if sample.provenance.kind == "recorded" else "hand_written",
            provenance_line=sample.provenance.line,
            cards=sample.medicines,
            ctx=ctx,
        )
        session, turn = start(session, ctx)
        for text in _walk(turn, session, ctx):
            seen.setdefault(text, None)
    return list(seen)
