"""The typed-answer parser (plan 02-08): normaliser, numbers, negation-first yes and no, corrections, closed choices."""

from pathlib import Path

import pytest

from app.refdata.loader import get_reference_data
from app.rx.utterance import Parsed, ParseCtx, normalise, numbers, parse

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def ref():
    return get_reference_data(DATA)


def confirm_ctx(ref, strength="650", **current):
    return ParseCtx(
        awaiting="confirm",
        lexicon=ref.lexicon,
        intents=ref.intents,
        current={"strength": strength, **current},
    )


STRENGTH_OPTIONS = (("strength:500", "500"), ("strength:650", "650"))


def closed_ctx(ref, field, options, kind="field", strength="650"):
    return ParseCtx(
        awaiting=kind,
        lexicon=ref.lexicon,
        intents=ref.intents,
        field=field,
        options=tuple(options),
        current={"strength": strength},
    )


def strength_ctx(ref):
    return closed_ctx(ref, "strength", STRENGTH_OPTIONS)


# -- the normaliser --------------------------------------------------------------------


def test_normalise_keeps_every_devanagari_vowel_sign():
    assert normalise("नहीं") == "नहीं"
    assert normalise("ठीक है!") == "ठीक है"
    assert normalise("  सही ,  है ") == "सही है"


def test_normalise_unifies_chandrabindu_with_anusvara_and_converts_digits():
    assert normalise("हाँ") == normalise("हां")
    assert normalise("१२") == "12"
    assert normalise("५ दिन") == "5 दिन"


def test_normalise_splits_digits_from_letters_and_reads_halves():
    assert normalise("650mg") == "650 mg"
    assert normalise("5दिन") == "5 दिन"
    assert normalise("1½") == "1.5"
    assert normalise("½") == "0.5"
    assert normalise("Pan-D") == "pan-d"


# -- numbers ---------------------------------------------------------------------------


def values(ref, text):
    return [value for value, _span in numbers(normalise(text).split(), ref.lexicon)]


def test_numbers_read_digits_and_english_words(ref):
    assert values(ref, "500") == [500]
    assert values(ref, "five hundred") == [500]
    assert values(ref, "six hundred and fifty") == [650]
    assert values(ref, "twenty five") == [25]


def test_numbers_read_hindi_words_with_sau_in_both_scripts(ref):
    assert values(ref, "paanch sau") == [500]
    assert values(ref, "chhe sau pachaas") == [650]
    assert values(ref, "पाँच सौ") == [500]
    assert values(ref, "das") == [10]
    assert values(ref, "bees") == [20]


def test_numbers_report_where_they_are(ref):
    found = numbers(normalise("paanch sau nahi chhe sau pachaas").split(), ref.lexicon)
    assert found == [(500, (0, 2)), (650, (3, 6))]


# -- yes and no: negation first ------------------------------------------------------------


@pytest.mark.parametrize("text", ["haan", "yes", "correct", "ठीक है", "Yes!", "ji", "haan ji", "theek hai"])
def test_these_are_a_yes_at_a_read_back(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("yes")


@pytest.mark.parametrize("text", ["no", "nahi", "theek nahi hai", "not 650", "nahi, galat", "ji nahi", "नहीं"])
def test_a_negated_answer_is_never_a_yes_or_a_set(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("no")


def test_an_answer_that_means_nothing_is_unclear(ref):
    for text in ("asdf qwerty", "", "   ", "???"):
        assert parse(text, confirm_ctx(ref)) == Parsed("unclear")


# -- corrections at a read-back -------------------------------------------------------------


@pytest.mark.parametrize("text", ["500, not 650", "650 nahi 500 chahiye", "500 not 650", "not 650, 500"])
def test_a_two_number_correction_sets_the_number_that_is_not_rejected(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("set", "strength", "500")


def test_the_rejected_number_is_found_by_adjacency_not_by_the_current_value(ref):
    # Current is 500; the caregiver says 500 and rejects 650: still a set to 500 (it is only an echo of the current one).
    assert parse("650 nahi 500", confirm_ctx(ref, strength="500")) == Parsed("set", "strength", "500")
    # Current is 650 but the caregiver rejects 500 and wants 650 again.
    assert parse("paanch sau nahi chhe sau pachaas", confirm_ctx(ref, strength="650")) == Parsed(
        "set", "strength", "650"
    )


def test_two_numbers_with_no_adjacent_negation_fall_back_to_the_current_value(ref):
    assert parse("500 650 theek nahi hai", confirm_ctx(ref, strength="650")) == Parsed("set", "strength", "500")


def test_two_numbers_with_nothing_to_decide_them_are_ambiguous(ref):
    assert parse("500 650", confirm_ctx(ref)) == Parsed("ambiguous", "strength")


def test_a_number_the_caregiver_rejects_is_a_no_even_when_it_is_not_the_current_one(ref):
    assert parse("not 500", confirm_ctx(ref)) == Parsed("no")
    assert parse("650 nahi", confirm_ctx(ref)) == Parsed("no")


def test_a_hindi_answer_in_devanagari_corrects_too(ref):
    assert parse("पाँच सौ", confirm_ctx(ref)) == Parsed("set", "strength", "500")


def test_a_bare_small_number_with_no_unit_is_never_guessed(ref):
    assert parse("2", confirm_ctx(ref)) == Parsed("unclear")


# -- closed choices ---------------------------------------------------------------------------


def test_a_number_chooses_the_option_with_that_number(ref):
    assert parse("650", strength_ctx(ref)) == Parsed("choose", "strength", "650", "strength:650")
    assert parse("500 mg", strength_ctx(ref)) == Parsed("choose", "strength", "500", "strength:500")


def test_a_hindi_negation_follows_the_number_it_rejects_at_a_closed_choice(ref):
    assert parse("500 nahi, 650", strength_ctx(ref)) == Parsed("choose", "strength", "650", "strength:650")


def test_an_english_negation_comes_before_the_number_it_rejects_at_a_closed_choice(ref):
    assert parse("500, not 650", strength_ctx(ref)) == Parsed("choose", "strength", "500", "strength:500")


def test_a_bare_yes_never_chooses_an_option(ref):
    for text in ("yes", "haan", "correct", "ji"):
        assert parse(text, strength_ctx(ref)) == Parsed("yes")


def test_an_answer_outside_the_options_is_unclear(ref):
    assert parse("800", strength_ctx(ref)) == Parsed("unclear")
    assert parse("asdf qwerty", strength_ctx(ref)) == Parsed("unclear")


# -- through the API: the caregiver types, Nadi reads it back, an explicit yes confirms (CONF-02, CONF-03, CONF-06) ------


def start_printed(client):
    res = client.post("/api/rx/sample/printed")
    assert res.status_code == 200, res.text
    return res.json()


def post_answer(client, turn, type_, value=None, expect=200):
    aw = turn["awaiting"]
    res = client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": type_, "value": value, "medicine_id": aw["medicine_id"], "expected_version": turn["version"]},
    )
    assert res.status_code == expect, res.text
    return res.json()


def at_dolo_650_read_back(client):
    turn = start_printed(client)
    assert turn["awaiting"]["field"] == "strength"
    turn = post_answer(client, turn, "choice", "strength:650")
    assert turn["awaiting"]["kind"] == "confirm"
    assert [s["text"] for s in turn["say"]][-1].startswith("Dolo 650")
    return turn


def test_a_typed_correction_is_read_back_and_an_explicit_yes_confirms_it(rx_client):
    turn = at_dolo_650_read_back(rx_client)

    turn = post_answer(rx_client, turn, "text", "500, not 650")
    assert [s["text"] for s in turn["say"]][-1].startswith("Dolo 500")
    assert turn["awaiting"]["kind"] == "confirm"
    assert [o["id"] for o in turn["awaiting"]["options"]] == ["correct", "change", "undo"]
    dolo = turn["view"]["medicines"][0]
    assert dolo["status"] == "pending" and dolo["pending_edit"] is True
    assert dolo["fields"]["strength"]["value"] == "500"
    assert dolo["fields"]["strength"]["source"] == "caregiver_text"

    turn = post_answer(rx_client, turn, "text", "haan")
    dolo = turn["view"]["medicines"][0]
    assert dolo["status"] == "confirmed" and dolo["pending_edit"] is False
    assert dolo["fields"]["strength"]["value"] == "500"
    assert turn["awaiting"]["medicine_id"] != dolo["id"]


def test_an_unclear_typed_answer_says_not_caught_and_keeps_the_question(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    again = post_answer(rx_client, turn, "text", "asdf qwerty")
    assert [s["text"] for s in again["say"]] == ["Sorry, I didn't catch that. Please tap or type your answer."]
    assert again["awaiting"] == turn["awaiting"]
    assert again["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"


@pytest.mark.parametrize("text", ["theek nahi hai", "not 650", "नहीं", "galat"])
def test_a_typed_no_is_never_a_yes(rx_client, text):
    turn = at_dolo_650_read_back(rx_client)
    after = post_answer(rx_client, turn, "text", text)
    assert after["view"]["medicines"][0]["status"] == "pending"
    assert after["awaiting"]["kind"] == "change_field"  # "no" at a read-back asks what to change


def test_a_typed_no_after_a_typed_change_undoes_it(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    turn = post_answer(rx_client, turn, "text", "500, not 650")
    undone = post_answer(rx_client, turn, "text", "nahi")
    assert undone["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"
    assert undone["view"]["medicines"][0]["pending_edit"] is False


def test_a_bare_typed_yes_at_a_closed_choice_only_asks_again(rx_client):
    turn = start_printed(rx_client)
    assert turn["awaiting"]["kind"] == "field"
    again = post_answer(rx_client, turn, "text", "haan")
    assert again["awaiting"] == turn["awaiting"]
    assert "Please choose one" in again["say"][-1]["text"]
    chosen = post_answer(rx_client, again, "text", "five hundred")
    assert chosen["view"]["medicines"][0]["fields"]["strength"]["value"] == "500"


def test_a_typed_answer_is_capped_checked_and_never_applied_to_a_stale_screen(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    post_answer(rx_client, turn, "text", "x" * 201, expect=422)
    post_answer(rx_client, turn, "text", "   ", expect=422)
    stale = dict(turn, version=turn["version"] - 1)
    post_answer(rx_client, stale, "text", "haan", expect=409)
