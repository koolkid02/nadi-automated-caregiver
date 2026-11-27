"""The server-driven dialog turn contract (ARCHITECTURE Pattern 2).

The browser never decides what Nadi says: every response carries `say[]`. In this
plan audio_url is always None; plan 01-07 fills it from committed Bulbul mp3s.
"""

from typing import Literal

from pydantic import BaseModel

from app.refdata.loader import ReferenceData, phrase

TEST_CALL_QUICK_REPLIES = ["OK"]


class Say(BaseModel):
    text: str
    lang: str
    audio_url: str | None = None
    phrase_id: str | None = None


class Received(BaseModel):
    kind: Literal["tap", "voice"]
    text: str | None = None
    note: str


class TurnOut(BaseModel):
    call_id: int
    state: Literal["active", "ended"]
    say: list[Say]
    expects: Literal["reply", "none"]
    quick_replies: list[str]
    ended: bool
    received: Received | None = None


def _say(ref: ReferenceData, lang: str, phrase_id: str) -> Say:
    return Say(text=phrase(ref, lang, phrase_id), lang=lang, phrase_id=phrase_id)


def test_call_opening(ref: ReferenceData, lang: str) -> list[Say]:
    """'Hello, this is Nadi. This is a test call.' (D-07), or the Hindi line."""
    return [_say(ref, lang, "test_call")]


def test_call_closing(ref: ReferenceData, lang: str, received: Received | None = None) -> list[Say]:
    """The goodbye line. `received` is accepted now so voice replies (01-07) can vary it."""
    return [_say(ref, lang, "test_call_end")]


def opening_turn(call_id: int, ref: ReferenceData, lang: str) -> TurnOut:
    return TurnOut(
        call_id=call_id,
        state="active",
        say=test_call_opening(ref, lang),
        expects="reply",
        quick_replies=list(TEST_CALL_QUICK_REPLIES),
        ended=False,
    )


def closing_turn(call_id: int, ref: ReferenceData, lang: str, received: Received) -> TurnOut:
    return TurnOut(
        call_id=call_id,
        state="ended",
        say=test_call_closing(ref, lang, received),
        expects="none",
        quick_replies=[],
        ended=True,
        received=received,
    )
