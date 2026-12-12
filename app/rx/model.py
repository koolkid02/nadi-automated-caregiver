"""The data shapes of one prescription's confirmation session (plan 02-04).

A prescription's whole dialog state is one `Session` document. It is changed only by the
pure reducer in app.rx.machine and saved only through app.rx.store with a version check.
Nothing here reads a file, a clock or the network.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.calls.turns import OptionOut, Say  # OptionOut lives in turns (TurnOut carries it) and is re-exported here
from app.refdata.loader import ReferenceData
from app.rx.matcher import BrandMatcher

AwaitingKind = Literal[
    "field", "confirm", "duration", "change_field", "brand_free", "remove_confirm", "edit", "summary", "done"
]
MedicineStatus = Literal["pending", "confirmed", "removed"]
InputSource = Literal["tap", "voice", "text"]


@dataclass(frozen=True)
class Ctx:
    """Everything the pure reducer needs from outside: reference data, the matcher, `now` and meal times.

    `now` is aware and passed in (the API passes clock.now()); the reducer never reads a clock.
    `meals` maps breakfast, lunch, dinner and bedtime to "HH:MM" (IST).
    """

    ref: ReferenceData
    matcher: BrandMatcher
    now: datetime
    meals: dict[str, str]


class FieldState(BaseModel):
    """One field of one medicine: what it says now and where that came from.

    source: "extracted" (the photo), "match" (filled from drugs.csv) or
    "caregiver_tap" / "caregiver_voice" / "caregiver_text". A caregiver-sourced field is
    never doubted again; `original` keeps the extracted value for Phase 4 EVAL-01.
    """

    value: Any = None
    confidence: float | None = None
    source: str = "extracted"
    original: Any = None

    @property
    def by_caregiver(self) -> bool:
        return self.source.startswith("caregiver")


class Awaiting(BaseModel):
    """The single thing Nadi is waiting for. `options` is the closed set a choice must come from."""

    kind: AwaitingKind
    medicine_id: str | None = None
    field: str | None = None
    reason: str | None = None
    options: list[OptionOut] = Field(default_factory=list)


class Medicine(BaseModel):
    id: str
    position: int
    origin: Literal["extracted", "caregiver"] = "extracted"
    status: MedicineStatus = "pending"
    fields: dict[str, FieldState]
    matched_family: str | None = None  # matcher family key
    matched_brand: str | None = None  # the drugs.csv brand of the resolved row
    generic_ingredients: str | None = None  # the drugs.csv composition of the resolved row
    ingredients: list[str] = Field(default_factory=list)  # canonical ingredient names
    match_tier: Literal["exact", "near", "none"] = "none"
    unsupported_reason: str | None = None
    is_sos: bool = False
    # {"field": last changed field, "snapshot": the medicine's state before the first pending change}
    pending_edit: dict[str, Any] | None = None
    confirmed_via: str | None = None
    note: str | None = None


class Session(BaseModel):
    prescription_id: str
    lang: str
    source: Literal["sample", "upload", "typed"]
    sample_id: str | None = None
    provenance_kind: Literal["recorded", "hand_written", "live"]
    provenance_line: str = ""
    medicines: list[Medicine] = Field(default_factory=list)
    cursor: str | None = None
    awaiting: Awaiting = Field(default_factory=lambda: Awaiting(kind="summary"))
    sos_explained: bool = False
    dup_cautioned: bool = False
    # "readback" is the Phase 2 caregiver read-aloud; "chat" (Phase 2.1) asks only the doubtful items. A session
    # saved before this field existed has no key and loads as "readback".
    mode: Literal["readback", "chat"] = "readback"
    # quick-call-doubts: True for a prescription sent from the patient's own screen. Its open doubts are not asked in the
    # chat: the setup call asks them by voice. A session saved before this field existed loads as False.
    call_doubts: bool = False
    # True when the caregiver saved the schedule from the meal-times screen, with no patient call. Loads as False when absent.
    saved_by_caregiver: bool = False
    version: int = 0


class Input(BaseModel):
    """One caregiver answer. `value` is an option id for "choice" and "yes"/"no"/"unclear" for "intent"."""

    type: Literal["choice", "intent", "text"]
    value: Any = None
    medicine_id: str | None = None
    source: InputSource = "tap"


class RxTurn(BaseModel):
    prescription_id: str
    version: int
    status: Literal["confirming", "summary", "done"]
    lang: str
    say: list[Say]
    awaiting: Awaiting
    view: dict[str, Any]
