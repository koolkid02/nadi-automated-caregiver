"""Table-driven prescription-pattern fixtures: every common written pattern gives the right schedule or a safe refusal.

Safe refusal = status sos (no fixed times) or unsupported (ask the caregiver / keep without reminders). Never a guessed
fixed dose time for a pattern we cannot read.
"""

from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.schedule.patterns import parse_pattern, resolve_slots

SH = get_reference_data(Path(__file__).resolve().parent.parent / "data").shorthand

# text -> ("ok", meals) | ("sos", ()) | ("unsupported", reason)
TABLE = [
    ("OD", ("ok", ("breakfast",))),
    ("od", ("ok", ("breakfast",))),
    ("BD", ("ok", ("breakfast", "dinner"))),
    ("BID", ("ok", ("breakfast", "dinner"))),
    ("TDS", ("ok", ("breakfast", "lunch", "dinner"))),
    ("TID", ("ok", ("breakfast", "lunch", "dinner"))),
    ("QID", ("ok", ("breakfast", "lunch", "dinner", "bedtime"))),
    ("HS", ("ok", ("bedtime",))),
    ("1-0-1", ("ok", ("breakfast", "dinner"))),
    ("1-1-1", ("ok", ("breakfast", "lunch", "dinner"))),
    ("0-0-1", ("ok", ("dinner",))),
    ("SOS", ("sos", ())),
    ("as needed", ("sos", ())),
    ("PRN", ("sos", ())),
    ("every 6-8 hours as needed", ("sos", ())),
    ("every 6 hours if needed", ("sos", ())),
    ("1 tab every 4-6 hrs when required", ("sos", ())),
    ("when required for fever", ("sos", ())),
    ("every 8 hours", ("unsupported", "hourly")),
    ("every 6 hours", ("unsupported", "hourly")),
    ("q8h", ("unsupported", "hourly")),
    ("8 AM, 2 PM, 9 PM", ("unsupported", "hourly")),
    ("8am 2pm 9pm", ("unsupported", "hourly")),
    ("once weekly", ("unsupported", "weekly")),
    ("every Sunday", ("unsupported", "weekly")),
    ("alternate days", ("unsupported", "alternate_days")),
    ("1-0-1 x 3d then 0-0-1", ("unsupported", "taper")),
    ("taper", ("unsupported", "taper")),
    ("stat", ("unsupported", "stat")),
    ("after meals", ("unsupported", "pattern_unreadable")),
    ("???", ("unsupported", "pattern_unreadable")),
]

_HS = ("ok", ("bedtime",))
_OD = ("ok", ("breakfast",))
_BD = ("ok", ("breakfast", "dinner"))
_TDS = ("ok", ("breakfast", "lunch", "dinner"))
_QID = ("ok", ("breakfast", "lunch", "dinner", "bedtime"))
_LUNCH = ("ok", ("lunch",))
_UNREADABLE = ("unsupported", "pattern_unreadable")
TABLE += [(t, _HS) for t in (
    "at night", "At Night", "night only", "Night Only", "every night", "nightly", "night", "at bedtime", "before sleeping", "HS",
    "1 tablet at night", "take 1 tablet at night", "raat ko", "\u0930\u093e\u0924 \u0915\u094b", "sote waqt", "\u0938\u094b\u0924\u0947 \u0938\u092e\u092f",
)]
TABLE += [(t, _OD) for t in (
    "in the morning", "every morning", "morning only", "once in the morning", "morning", "once daily", "once a day",
    "OD", "daily", "2 tablets in the morning", "subah", "\u0938\u0941\u092c\u0939",
)]
TABLE += [(t, _BD) for t in (
    "morning and night", "morning and evening", "twice a day", "twice daily", "two times a day", "BD", "bid",
    "din mein do baar", "\u0926\u093f\u0928 \u092e\u0947\u0902 \u0926\u094b \u092c\u093e\u0930",
)]
TABLE += [(t, _TDS) for t in (
    "thrice daily", "three times a day", "TDS", "TID", "teen baar", "\u0924\u0940\u0928 \u092c\u093e\u0930",
)]
TABLE += [(t, _QID) for t in ("four times a day", "QID")]
TABLE += [(t, _LUNCH) for t in ("afternoon", "at noon", "after lunch only")]
TABLE += [
    ("every night as needed", ("sos", ())),
    ("at night if needed", ("sos", ())),
    ("every 6-8 hours as needed for fever", ("sos", ())),
    ("8 or 9", _UNREADABLE),
    ("as directed", _UNREADABLE),
    ("sometimes", _UNREADABLE),
    ("at night weekly", ("unsupported", "weekly")),
    ("every night for 3 days then stop", ("unsupported", "taper")),
    ("every 8 hours", ("unsupported", "hourly")),
    ("at 10 pm", ("unsupported", "hourly")),
]


@pytest.mark.parametrize("text,expected", TABLE)
def test_pattern_fixture(text, expected):
    parsed = parse_pattern(text, SH)
    kind, detail = expected
    assert parsed.status == kind, (text, parsed)
    if kind == "ok":
        assert tuple(m for m, _ in resolve_slots(parsed, 1.0)) == detail
    elif kind == "sos":
        assert parsed.slots == ()
    else:
        assert parsed.reason == detail and parsed.slots == ()


@pytest.mark.parametrize("text", ["every 6-8 hours as needed", "SOS when in pain", "paracetamol as needed"])
def test_as_needed_is_never_a_fixed_morning_dose(text):
    parsed = parse_pattern(text, SH)
    assert parsed.status in ("sos", "unsupported") and parsed.slots == ()


def test_printed_at_night_row_becomes_a_bedtime_medicine_through_the_pipeline():
    """Extraction row Cetirizine 10 mg, 1 tablet, "at night", 5 days: scheduled at bedtime, not "Check this"."""
    from datetime import datetime

    from app.calls.slots import DEFAULT_MEAL_TIMES
    from app.clock import IST
    from app.rx.extraction import facts, to_medicines
    from app.rx.machine import Ctx
    from app.rx.matcher import BrandMatcher
    from app.samples import FIELDS, FieldView, MedicineCard

    ref = get_reference_data(Path(__file__).resolve().parent.parent / "data")
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=datetime(2026, 11, 28, 15, 0, tzinfo=IST), meals=dict(DEFAULT_MEAL_TIMES))
    row = {"brand": "Cetirizine", "strength": "10 mg", "dose_count": 1, "pattern": "at night", "duration_days": 5}
    fields = {
        name: FieldView(value=row.get(name), display=str(row.get(name, "")), confidence=0.95, level="high")
        for name in FIELDS
    }
    card = MedicineCard(position=1, title="Cetirizine", fields=fields, summary="")
    (med,) = to_medicines([card], ctx)
    assert med.unsupported_reason is None
    f = facts(med, ctx)
    assert resolve_slots(f.pattern, f.dose_count) == (("bedtime", 1.0),)


@pytest.mark.parametrize("text", ["Cetirizine 10 at night", "Cetirizine 10 mg every night 5 days"])
def test_typed_at_night_reads_as_hs(text):
    from datetime import datetime

    from app.calls.slots import DEFAULT_MEAL_TIMES
    from app.clock import IST
    from app.rx.machine import Ctx
    from app.rx.matcher import BrandMatcher
    from app.rx.typed import parse_medicine

    ref = get_reference_data(Path(__file__).resolve().parent.parent / "data")
    ctx = Ctx(ref=ref, matcher=BrandMatcher(ref), now=datetime(2026, 11, 28, 15, 0, tzinfo=IST), meals=dict(DEFAULT_MEAL_TIMES))
    fields = parse_medicine(text, ctx)
    assert fields["brand"] == "Cetirizine" and fields["pattern"] == "HS"
    assert parse_pattern(fields["pattern"], ref.shorthand).slots == (("bedtime", None),)
