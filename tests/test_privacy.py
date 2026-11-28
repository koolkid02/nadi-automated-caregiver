"""The scrubber removes every listed identifier before text reaches an LLM, and fails closed (SAFE-02, T-02-22, T-02-24).

234567890124 is Verhoeff-valid, so Presidio's checksum recognizer fires on it; 234567890123 is not, and is caught only
by the any-12-digit pattern. Every case here is a real input to Scrubber.scrub; nothing is mocked but the inner LLM.
"""

import asyncio
import logging
import re

import pytest

from app.privacy import Scrubber, ScrubbedLLM
from app.providers.base import ProviderUnavailable

REDACT = ("Kamla Devi", "कमला देवी", "Ravi Kumar", "9876543210", "9123456780")


@pytest.fixture(scope="module")
def scrubber():
    return Scrubber()


@pytest.mark.parametrize(
    ("text", "placeholder"),
    [
        ("my aadhaar is 2345 6789 0124", "<AADHAAR>"),  # checksum-valid, spaced
        ("my aadhaar is 234567890124", "<AADHAAR>"),  # checksum-valid, unspaced
        ("my aadhaar is 2345 6789 0123", "<AADHAAR>"),  # checksum-invalid: the 12-digit pattern still removes it
        ("2345-6789-0123", "<AADHAAR>"),
        ("pan ABCDE1234F", "<PAN>"),
        ("pan abcde1234f", "<PAN>"),
        ("abha 12-3456-7890-1234", "<ABHA>"),
        ("abha 12345678901234", "<ABHA>"),
        ("health id kamla.devi@abdm", "<ABHA>"),
        ("kamla.devi@sbx", "<ABHA>"),
        ("call +91 98765 43210", "<MOBILE>"),
        ("call +919876543210", "<MOBILE>"),
        ("call 9876543210", "<MOBILE>"),
        ("call 98765 43210", "<MOBILE>"),
        ("call 9876 543 210", "<MOBILE>"),
        ("call 098765 43210", "<MOBILE>"),
        ("call ९८७६५४३२१०", "<MOBILE>"),  # Devanagari digits
        ("आधार २३४५ ६७८९ ०१२४", "<AADHAAR>"),
    ],
)
def test_each_identifier_is_replaced(scrubber, text, placeholder):
    result = scrubber.scrub(text)
    assert placeholder in result.text, result.text
    assert result.found
    # No run of digits is left to send.
    assert result.refused is False
    assert not re.search(r"\d{4}", result.text), result.text


@pytest.mark.parametrize(
    ("text", "gone", "replacement"),
    [
        ("Kamla ji ka 500 wala", "Kamla", "<NAME>"),
        ("kamla ji ka 500 wala", "kamla", "<NAME>"),
        ("Kamla Devi ko do", "Devi", "<NAME>"),
        ("कमला देवी को दो", "कमला", "<NAME>"),
        ("कमला देवी को दो", "देवी", "<NAME>"),
        ("Ravi Kumar said 650", "Ravi", "<NAME>"),
        ("ask RAVI about it", "RAVI", "<NAME>"),
        ("call 91234 56780", "91234", "<MOBILE>"),
        ("call 9123456780", "9123456780", "<MOBILE>"),
        ("call +91 9123456780", "9123456780", "<MOBILE>"),
        ("her number is 98765-43210", "98765", "<MOBILE>"),
    ],
)
def test_names_and_stored_phone_numbers_are_removed(scrubber, text, gone, replacement):
    result = scrubber.scrub(text, redact=REDACT)
    assert gone not in result.text
    assert replacement in result.text
    assert result.refused is False


@pytest.mark.parametrize(
    "text",
    [
        "Dolo 650 not 500 for 5 days",
        "take 1500 1000 2000 units",
        "make it the bigger tablet",
        "after food, twice a day for 10 days",
        "paanch sau wali goli",
        "1-0-1 for 30 days",
    ],
)
def test_ordinary_corrections_come_back_unchanged(scrubber, text):
    result = scrubber.scrub(text, redact=REDACT)
    assert result.text == text
    assert result.found == ()
    assert result.refused is False


def test_found_names_the_kinds_never_the_values(scrubber):
    result = scrubber.scrub("pan ABCDE1234F and 9876543210 for Kamla", redact=("Kamla Devi",))
    assert set(result.found) == {"pan", "mobile", "name"}
    assert "ABCDE1234F" not in repr(result.found)


def test_eight_digits_that_survive_are_refused(scrubber):
    result = scrubber.scrub("my code is 12345678 ok")
    assert result.refused is True
    assert scrubber.scrub("code 1234567 ok").refused is False  # seven is not a run of eight


def test_a_long_digit_string_in_another_script_is_refused_or_removed(scrubber):
    result = scrubber.scrub("कोड १२३४५६७८९०१२३४५६")
    assert result.refused is True


def test_an_empty_redact_entry_changes_nothing(scrubber):
    assert scrubber.scrub("hello 500", redact=("", "  ", None)).text == "hello 500"  # type: ignore[arg-type]


def test_scrubbing_is_idempotent(scrubber):
    once = scrubber.scrub("Kamla Devi 9876543210 ABCDE1234F", redact=REDACT)
    assert scrubber.scrub(once.text, redact=REDACT).text == once.text


# -- ScrubbedLLM ---------------------------------------------------------------------------------------


class Recorder:
    name = "recorder"
    live = True

    def __init__(self):
        self.calls = []

    async def classify_json(self, *, system, text, schema, redact=()):
        self.calls.append({"system": system, "text": text, "schema": schema, "redact": tuple(redact)})
        return {"op": "unclear", "field": None, "value": None}


def test_the_inner_llm_receives_no_name_no_phone_no_id():
    inner = Recorder()
    llm = ScrubbedLLM(inner, Scrubber())
    text = "Kamla Devi, 9876543210, ABCDE1234F, 2345 6789 0124, 12-3456-7890-1234 wants the bigger one"
    asyncio.run(llm.classify_json(system="fixed", text=text, schema={"type": "object"}, redact=REDACT))
    (call,) = inner.calls
    for secret in ("Kamla", "Devi", "9876543210", "ABCDE1234F", "2345", "6789", "0124", "3456", "7890"):
        assert secret not in call["text"], secret
    assert call["system"] == "fixed" and call["schema"] == {"type": "object"}
    assert call["redact"] == ()  # the names stop at the wrapper; the adapter never sees them


def test_the_wrapper_is_named_for_its_inner_and_is_live_when_it_is():
    llm = ScrubbedLLM(Recorder(), Scrubber())
    assert llm.name == "scrubbed:recorder" and llm.live is True
    assert llm.inner.name == "recorder"


def test_a_refused_utterance_never_reaches_the_inner_llm():
    inner = Recorder()
    llm = ScrubbedLLM(inner, Scrubber())
    with pytest.raises(ProviderUnavailable):
        asyncio.run(llm.classify_json(system="s", text="my code is 12345678 ok", schema={}))
    assert inner.calls == []


def test_nothing_writes_the_utterance_to_the_log(caplog):
    caplog.set_level(logging.DEBUG)
    inner = Recorder()
    llm = ScrubbedLLM(inner, Scrubber())
    secret = "Kamla Devi 9876543210 zebra-unique-word"
    asyncio.run(llm.classify_json(system="s", text=secret, schema={}, redact=REDACT))
    with pytest.raises(ProviderUnavailable):
        asyncio.run(llm.classify_json(system="s", text="zebra-unique-word 12345678", schema={}))
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "zebra-unique-word" not in text and "Kamla" not in text and "9876543210" not in text
