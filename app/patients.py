"""Patient profile models with strict validation (PROF-01, PROF-02, PROF-03)."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONSENT_TEXT_VERSION = "2026-11-27.v1"

CONSENT_TEXTS = {
    "calls": "The patient has agreed to receive reminder calls from Nadi.",
    "caregiver_view": "The patient agrees that the caregiver may see which doses were confirmed.",
}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MEAL_ORDER_MSG = "Meal times must be in order: breakfast, lunch, dinner, bedtime"


def normalize_indian_mobile(raw: str) -> str:
    """Return '+91' + 10 digits, or raise ValueError.

    Accepts spaces, dashes, dots, parentheses, and a +91 / 91 / 0 prefix.
    The 10 digits must start with 6-9.
    """
    s = re.sub(r"[\s\-.()]", "", raw or "")
    if s.startswith("+91"):
        s = s[3:]
    elif s.startswith("91") and len(s) == 12:
        s = s[2:]
    elif s.startswith("0") and len(s) == 11:
        s = s[1:]
    if not re.fullmatch(r"[6-9]\d{9}", s):
        raise ValueError("Enter a 10-digit Indian mobile number starting with 6-9")
    return "+91" + s


def _clean_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 80:
        raise ValueError("Name must be 1 to 80 characters")
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        raise ValueError("Name must not contain control characters")
    return value


class MealTimes(BaseModel):
    breakfast: str = "08:00"
    lunch: str = "13:30"
    dinner: str = "20:30"
    bedtime: str = "22:00"

    @field_validator("breakfast", "lunch", "dinner", "bedtime")
    @classmethod
    def _valid_time(cls, v: str) -> str:
        if not _TIME_RE.match(v):
            raise ValueError("Use a time as HH:MM between 00:00 and 23:59")
        return v

    @model_validator(mode="after")
    def _ordered(self) -> "MealTimes":
        # Zero-padded HH:MM compares correctly as a string.
        if not (self.breakfast < self.lunch < self.dinner < self.bedtime):
            raise ValueError(_MEAL_ORDER_MSG)
        return self


class PatientIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)
    phone: str
    language: Literal["en", "hi"]
    caregiver_name: str = Field(min_length=1)
    caregiver_phone: str
    meal_times: MealTimes = Field(default_factory=MealTimes)
    # Two independent consents (PROF-03): never derived from each other.
    consent_calls: bool = False
    consent_caregiver_view: bool = False

    @field_validator("name", "caregiver_name")
    @classmethod
    def _names(cls, v: str) -> str:
        return _clean_name(v)

    @field_validator("phone", "caregiver_phone")
    @classmethod
    def _phones(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class PatientOut(PatientIn):
    consent_recorded_at: str | None = None
    consent_text_version: str | None = None
    updated_at: str | None = None
