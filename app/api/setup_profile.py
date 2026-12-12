"""The caregiver setup profile (the 4-step setup): GET/PUT /api/setup/profile, and the stock counts of step 3.

Strict: unknown fields are rejected, every string and list is capped. The patient, meals and consent land in the existing
patients row (so the consent stamping, the dose ticks and the patient chat keep reading what they always read); the rest
is in patient_profile / patient_contacts / patient_settings (app.profile_settings, which also says which rules are enforced).
"""

import re
import sqlite3
import unicodedata
from datetime import timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app import profile_settings
from app.api.chat import TypedIn
from app.api.patient import get_conn
from app.patients import CONSENT_TEXT_VERSION, MealTimes, normalize_indian_mobile

router = APIRouter()

MAX_LIST = 20
MAX_ITEM = 60
MAX_CONTACTS = 5
MAX_BUDGET = 1_000_000
WELCOME_LABEL = "welcome"
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WINDOWS = ("morning", "lunch", "evening", "night")


def _text(value: str, limit: int, *, required: bool = False) -> str:
    value = (value or "").strip()
    if required and not value:
        raise ValueError("This is required")
    if len(value) > limit:
        raise ValueError(f"At most {limit} characters")
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        raise ValueError("No control characters")
    return value


def _phone(value: str) -> str:
    return normalize_indian_mobile(value)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PatientPart(_Strict):
    name: str
    nickname: str = ""
    phone: str
    phone_type: Literal["basic", "smartphone"] = "basic"
    language: Literal["en", "hi"] = "en"

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _text(v, 80, required=True)

    @field_validator("nickname")
    @classmethod
    def _nick(cls, v: str) -> str:
        return _text(v, 40)

    @field_validator("phone")
    @classmethod
    def _ph(cls, v: str) -> str:
        return _phone(v)


class Quiet(_Strict):
    enabled: bool = False  # opt-in: an old body without it means no quiet hours
    from_: str = Field("22:00", alias="from")
    to: str = "07:00"
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @field_validator("from_", "to")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        if not _TIME.match(v):
            raise ValueError("Use a time as HH:MM")
        return v


class Contact(_Strict):
    name: str
    phone: str

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _text(v, 80, required=True)

    @field_validator("phone")
    @classmethod
    def _ph(cls, v: str) -> str:
        return _phone(v)


class Doctor(_Strict):
    name: str = ""
    phone: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _text(v, 80)

    @field_validator("phone")
    @classmethod
    def _ph(cls, v: str) -> str:
        v = (v or "").strip()
        return _phone(v) if v else ""


def _items(values: list[str]) -> list[str]:
    if len(values) > MAX_LIST:
        raise ValueError(f"At most {MAX_LIST} items")
    seen: dict[str, str] = {}
    for raw in values:
        text = _text(raw, MAX_ITEM)
        if text:
            seen.setdefault(text.casefold(), text)
    return list(seen.values())


class Health(_Strict):
    allergies: list[str] = []
    conditions: list[str] = []
    diet: list[str] = []
    doctor: Doctor = Doctor()

    @field_validator("allergies", "conditions", "diet")
    @classmethod
    def _list(cls, v: list[str]) -> list[str]:
        return _items(v)


class Rules(_Strict):
    reminders: bool = True
    meals: bool = True
    walk_water: bool = True
    feeling: bool = True
    missed_dose_retry: bool = True
    urgent_words: bool = True
    order_mode: Literal["ask", "budget"] = "ask"
    budget: int | None = Field(None, ge=0, le=MAX_BUDGET)
    pharmacy: str = ""

    @field_validator("pharmacy")
    @classmethod
    def _pharmacy(cls, v: str) -> str:
        return _text(v, 80)

    @model_validator(mode="after")
    def _budget_needed(self) -> "Rules":
        if self.order_mode == "budget" and not self.budget:
            raise ValueError("Set a monthly budget, or choose Ask me first")
        return self


class Consent(_Strict):
    calls: bool | None = None
    caregiver_view: bool | None = None


class ProfileIn(_Strict):
    patient: PatientPart
    call_windows: list[Literal["morning", "lunch", "evening", "night"]] = []
    quiet: Quiet = Quiet()
    contacts: list[Contact] = []
    health: Health = Health()
    meals: MealTimes = MealTimes()
    rules: Rules = Rules()
    consent: Consent | None = None  # optional: absent keeps what is stored (a first save: caregiver view on, calls off)

    @field_validator("call_windows")
    @classmethod
    def _windows(cls, v: list[str]) -> list[str]:
        return [w for w in WINDOWS if w in v]

    @field_validator("contacts")
    @classmethod
    def _contacts(cls, v: list[Contact]) -> list[Contact]:
        if len(v) > MAX_CONTACTS:
            raise ValueError(f"At most {MAX_CONTACTS} contacts")
        return v


def _consent_values(consent: Consent | None) -> dict[str, bool]:
    return {} if consent is None else {k: v for k, v in consent.model_dump().items() if v is not None}


def _public(profile: dict | None) -> dict:
    """The profile as the setup page sends it back: no read-only fields, so GET output is always a valid PUT body."""
    if profile is None:
        return {}
    out = {k: v for k, v in profile.items() if k not in ("saved", "consent")}
    out["consent"] = {"calls": profile["consent"]["calls"], "caregiver_view": profile["consent"]["caregiver_view"]}
    return out


@router.get("/api/setup/profile")
def read_setup_profile(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """The profile, or {} before any patient exists (the page then starts from its own defaults)."""
    return _public(profile_settings.read_profile(conn))


@router.put("/api/setup/profile")
def save_setup_profile(body: ProfileIn, request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    data = body.model_dump(by_alias=True)
    data["consent"] = _consent_values(body.consent)
    profile_settings.write_profile(conn, data, request.app.state.clock.now_iso(), CONSENT_TEXT_VERSION)
    from app import profile_flags

    flagged = profile_flags.medicine_flag_events(conn, request.app.state.clock.now_iso())  # medicines already on the schedule
    conn.commit()
    for event_type, payload in flagged:
        request.app.state.bus.publish(event_type, payload)
    saved = profile_settings.read_profile(conn)
    return {**_public(saved), "warnings": profile_settings.warnings_for(saved)}


@router.get("/api/setup/voice-preview")
async def voice_preview(request: Request, lang: Literal["en", "hi"] = "en") -> dict:
    """The welcome line in Nadi's voice, so the caregiver can hear the language before the call. Audio only when it exists."""
    from app.api.calls import _ref
    from app.refdata.loader import phrase

    text = phrase(_ref(request), lang, "test_call")
    audio_url = None
    try:
        audio_url = await request.app.state.providers.tts.audio_url(text, lang)
    except Exception:
        audio_url = None  # the browser voice and the caption still work
    return {"text": text, "lang": lang, "audio_url": audio_url}


@router.post("/api/setup/welcome-call")
async def welcome_call(request: Request) -> dict:
    """Ring the simulated phone with a welcome call. Her tap on OK records her consent to the daily calls (calls.py)."""
    from app.api.calls import _open
    from app.calls.orchestrator import TEST_KIND, expire_ringing

    state = request.app.state
    conn = _open(request)
    try:
        patient = conn.execute("SELECT language FROM patients WHERE id = 1").fetchone()
        if patient is None:
            raise HTTPException(status_code=409, detail="Save the profile first")
        now = state.clock.now()
        expire_ringing(conn, state.bus, now)
        if conn.execute("SELECT 1 FROM calls WHERE state IN ('ringing', 'active') LIMIT 1").fetchone():
            return {"placed": False, "call_id": None, "reason": "busy"}
        iso = now.astimezone(timezone.utc).isoformat(timespec="microseconds")  # the format expire_ringing compares
        cur = conn.execute(
            "INSERT INTO calls (patient_id, kind, slot_label, slot_at, language, state, created_at) "
            "VALUES (1, ?, ?, ?, ?, 'ringing', ?)",
            (TEST_KIND, WELCOME_LABEL, iso, patient["language"], iso),
        )
        call_id = cur.lastrowid
        conn.commit()
        language = patient["language"]
    finally:
        conn.close()
    await state.providers.telephony.place_call(call_id=call_id, kind=TEST_KIND, language=language, slot_label=WELCOME_LABEL)
    return {"placed": True, "call_id": call_id, "reason": None}


class StockItem(_Strict):
    medicine_id: int
    stock_left: float = Field(ge=0, le=100000)


class StockIn(_Strict):
    items: list[StockItem] = Field(max_length=50)


@router.put("/api/setup/stock")
def save_stock(body: StockIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Step 3: how many tablets are left of each medicine on the confirmed schedule (stock_left)."""
    saved = 0
    for item in body.items:
        cur = conn.execute(
            "UPDATE medicines SET stock_left = ? WHERE id = ? AND patient_id = 1 AND active = 1", (item.stock_left, item.medicine_id)
        )
        saved += cur.rowcount
    if body.items and saved != len(body.items):
        conn.rollback()
        raise HTTPException(status_code=404, detail="One of these medicines is not on the current schedule")
    conn.commit()
    rows = conn.execute(
        "SELECT id, COALESCE(matched_brand, brand) AS name, strength, stock_left FROM medicines WHERE patient_id = 1 AND active = 1 ORDER BY position"
    ).fetchall()
    return {"medicines": [dict(r) for r in rows]}


@router.get("/api/setup/stock")
def read_stock(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    rows = conn.execute(
        "SELECT id, COALESCE(matched_brand, brand) AS name, strength, stock_left FROM medicines WHERE patient_id = 1 AND active = 1 ORDER BY position"
    ).fetchall()
    return {"medicines": [dict(r) for r in rows]}


@router.post("/api/setup/typed")
async def setup_typed(body: TypedIn, request: Request):
    """Step 2, "Type medicines instead": the typed list opens the same read-back as a photo does (RxTurn)."""
    from app.api import rx
    from app.api.chat import typed_prescription

    rx_id, session, turn, ctx = typed_prescription(request, body.text, "readback")
    return await rx.respond(request, rx_id, session, turn, ctx)
