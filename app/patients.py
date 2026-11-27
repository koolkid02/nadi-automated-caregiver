"""Patient profile models. Task 3 of plan 01-01 adds the strict validators."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CONSENT_TEXT_VERSION = "2026-11-27.v1"

CONSENT_TEXTS = {
    "calls": "The patient has agreed to receive reminder calls from Nadi.",
    "caregiver_view": "The patient agrees that the caregiver may see which doses were confirmed.",
}


class MealTimes(BaseModel):
    breakfast: str = "08:00"
    lunch: str = "13:30"
    dinner: str = "20:30"
    bedtime: str = "22:00"


class PatientIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)
    phone: str = Field(min_length=1)
    language: Literal["en", "hi"]
    caregiver_name: str = Field(min_length=1)
    caregiver_phone: str = Field(min_length=1)
    meal_times: MealTimes = Field(default_factory=MealTimes)
    consent_calls: bool = False
    consent_caregiver_view: bool = False


class PatientOut(PatientIn):
    consent_recorded_at: str | None = None
    consent_text_version: str | None = None
    updated_at: str | None = None
