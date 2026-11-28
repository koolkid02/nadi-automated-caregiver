"""Doubt policy (stub for the RED step)."""

from dataclasses import dataclass

from app.samples import HIGH_AT

CONFIDENCE_AT = HIGH_AT
PATTERN_CHOICES = ("1-0-0", "0-1-0", "0-0-1", "1-0-1", "1-1-1", "OD", "BD", "TDS", "QID", "HS", "SOS")


@dataclass(frozen=True)
class Option:
    id: str
    label: str


@dataclass(frozen=True)
class Doubt:
    field: str
    reason: str
    options: tuple[Option, ...]


NONE_OF_THESE = Option("brand:__none__", "None of these")
DOSE_CHOICES: tuple[Option, ...] = ()
FOOD_CHOICES: tuple[Option, ...] = ()
FORM_CHOICES: tuple[Option, ...] = ()


def pattern_neighbours(code):
    raise NotImplementedError


def doubts_for(values, confidences, match, matcher, *, pattern_status, pattern_code, letter_code, food_state):
    raise NotImplementedError
