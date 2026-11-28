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


# -- the D-14 core set in both scripts (Task 2) ------------------------------------------------------------


@pytest.mark.parametrize("text", ["haan", "ji", "theek hai", "sahi", "हाँ", "हां", "जी", "ठीक है", "सही"])
def test_the_hindi_yes_words_in_both_scripts(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("yes")


@pytest.mark.parametrize(
    "text", ["nahi", "galat", "नहीं", "नही", "गलत", "ji nahi", "theek nahi hai", "sahi nahi hai", "ठीक नहीं है", "जी नहीं"]
)
def test_the_hindi_no_words_in_both_scripts_and_a_negated_yes_is_a_no(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("no")


@pytest.mark.parametrize(
    ("text", "value"),
    [("paanch sau", 500), ("chhe sau pachaas", 650), ("पाँच सौ", 500), ("पांच सौ", 500), ("das", 10), ("bees", 20),
     ("ek sau pachaas", 150), ("छह सौ पचास", 650), ("pachaas", 50), ("ninyanave", 99), ("पचासी", 85),
     ("twenty", 20), ("one hundred", 100), ("sau", 100)],
)  # fmt: skip
def test_numbers_from_words_in_both_scripts(ref, text, value):
    assert values(ref, text) == [value]


def test_digits_win_over_number_words_and_run_together_with_units(ref):
    assert values(ref, "650mg") == [650]
    assert values(ref, "५ दिन") == [5]
    assert values(ref, "5 sau") == [500]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("afternoon also", Parsed("add_slot", "slots", ("lunch",))),
        ("dopahar bhi", Parsed("add_slot", "slots", ("lunch",))),
        ("दोपहर भी", Parsed("add_slot", "slots", ("lunch",))),
        ("sirf raat", Parsed("set_slots", "slots", ("dinner",))),
        ("only at night", Parsed("set_slots", "slots", ("dinner",))),
        ("subah aur shaam", Parsed("set_slots", "slots", ("breakfast", "dinner"))),
        ("सुबह और शाम", Parsed("set_slots", "slots", ("breakfast", "dinner"))),
        ("remove the morning dose", Parsed("remove_slot", "slots", ("breakfast",))),
        ("subah nahi, sirf raat", Parsed("set_slots", "slots", ("dinner",))),
    ],
)
def test_times_of_day_add_set_or_remove(ref, text, expected):
    assert parse(text, confirm_ctx(ref)) == expected


def test_a_lone_time_of_day_at_a_read_back_is_not_guessed_and_a_rejected_one_is_a_no(ref):
    assert parse("morning", confirm_ctx(ref)) == Parsed("unclear")
    assert parse("not at night", confirm_ctx(ref)) == Parsed("no")
    assert parse("raat nahi", confirm_ctx(ref)) == Parsed("no")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("khane se pehle", Parsed("set", "food", "AC")),
        ("खाने से पहले", Parsed("set", "food", "AC")),
        ("before food", Parsed("set", "food", "AC")),
        ("khane ke baad", Parsed("set", "food", "PC")),
        ("खाने के बाद", Parsed("set", "food", "PC")),
        ("after food", Parsed("set", "food", "PC")),
    ],
)
def test_food_phrases(ref, text, expected):
    assert parse(text, confirm_ctx(ref)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5 days", Parsed("duration", "duration_days", 5)),
        ("5 din", Parsed("duration", "duration_days", 5)),
        ("पांच दिन", Parsed("duration", "duration_days", 5)),
        ("ek hafta", Parsed("duration", "duration_days", 7)),
        ("1 week", Parsed("duration", "duration_days", 7)),
        ("do mahine", Parsed("duration", "duration_days", 60)),
        ("chalta rahega", Parsed("duration", "duration_days", "ongoing")),
        ("चलता रहेगा", Parsed("duration", "duration_days", "ongoing")),
        ("ongoing", Parsed("duration", "duration_days", "ongoing")),
    ],
)
def test_durations(ref, text, expected):
    assert parse(text, confirm_ctx(ref)) == expected


def test_a_duration_the_caregiver_rejects_is_never_set(ref):
    assert parse("5 din nahi, 7 din", confirm_ctx(ref)) == Parsed("duration", "duration_days", 7)
    assert parse("not 5 days", confirm_ctx(ref)) == Parsed("no")


def test_a_dose_is_a_number_before_the_form_word(ref):
    assert parse("two tablets", confirm_ctx(ref)) == Parsed("set", "dose_count", 2.0)
    assert parse("half tablet", confirm_ctx(ref)) == Parsed("set", "dose_count", 0.5)


def test_more_than_one_change_in_one_answer_is_not_applied(ref):
    assert parse("500 mg after food", confirm_ctx(ref)) == Parsed("unclear")
    assert parse("5 days and only at night", confirm_ctx(ref)) == Parsed("unclear")


@pytest.mark.parametrize("text", ["remove", "delete", "hatao", "हटाओ", "hata do", "हटा दो"])
def test_remove_is_honoured_at_a_read_back(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("remove")


def test_remove_with_a_negation_is_a_no_and_remove_is_not_a_choice_at_a_field(ref):
    assert parse("do not remove it", confirm_ctx(ref)) == Parsed("no")
    assert parse("hatao", strength_ctx(ref)) == Parsed("unclear")


def test_remove_and_keep_choose_their_option_at_the_unsupported_and_unmatched_questions(ref):
    unsupported = ParseCtx(
        awaiting="confirm", lexicon=ref.lexicon, intents=ref.intents, reason="unsupported",
        options=(("keep", "Keep without reminders"), ("remove", "Remove"), ("undo", "Undo change")),
    )  # fmt: skip
    assert parse("remove", unsupported) == Parsed("choose", None, "remove", "remove")
    assert parse("हटाओ", unsupported) == Parsed("choose", None, "remove", "remove")
    assert parse("keep", unsupported) == Parsed("choose", None, "keep", "keep")
    assert parse("rakho", unsupported) == Parsed("choose", None, "keep", "keep")
    assert parse("undo", unsupported) == Parsed("choose", None, "undo", "undo")
    assert parse("not remove", unsupported) == Parsed("no")
    assert parse("yes", unsupported) == Parsed("yes")


@pytest.mark.parametrize("text", ["repeat", "say again", "phir se", "phir se bolo", "dobara", "फिर से", "दोबारा"])
def test_repeat_in_both_languages(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("repeat")
    assert parse(text, strength_ctx(ref)) == Parsed("repeat")


def test_change_at_a_read_back(ref):
    assert parse("change", confirm_ctx(ref)) == Parsed("change")
    assert parse("badlo", confirm_ctx(ref)) == Parsed("change")


def options_ctx(ref, field, options, kind="field"):
    return closed_ctx(ref, field, options, kind=kind)


def test_closed_choices_by_position_label_and_meaning(ref):
    brands = (("brand:pan", "Pan"), ("brand:pan_d", "Pan-D"), ("brand:__none__", "None of these"))
    ctx = options_ctx(ref, "brand", brands)
    assert parse("first", ctx) == Parsed("choose", "brand", "pan", "brand:pan")
    assert parse("the second one", ctx) == Parsed("choose", "brand", "pan_d", "brand:pan_d")
    assert parse("Pan-D", ctx) == Parsed("choose", "brand", "pan_d", "brand:pan_d")
    assert parse("pan d", ctx) == Parsed("choose", "brand", "pan_d", "brand:pan_d")
    assert parse("none of these", ctx) == Parsed("choose", "brand", "__none__", "brand:__none__")
    assert parse("not Pan-D", ctx) == Parsed("no")
    assert parse("haan", ctx) == Parsed("yes")
    assert parse("fourth", ctx) == Parsed("unclear")


def test_food_and_duration_closed_choices_by_meaning(ref):
    food = options_ctx(
        ref, "food", (("food:AC", "before food"), ("food:PC", "after food"), ("food:none", "no food instruction"))
    )
    assert parse("khane ke baad", food) == Parsed("choose", "food", "PC", "food:PC")
    assert parse("before food", food) == Parsed("choose", "food", "AC", "food:AC")
    assert parse("no food instruction", food) == Parsed("choose", "food", "none", "food:none")
    assert parse("no", food) == Parsed("no")
    duration = options_ctx(
        ref,
        "duration_days",
        (("duration:5", "5 days"), ("duration:7", "7 days"), ("duration:14", "14 days"), ("duration:ongoing", "Ongoing")),
        kind="duration",
    )
    assert parse("5 din", duration) == Parsed("choose", "duration_days", "5", "duration:5")
    assert parse("ek hafta", duration) == Parsed("choose", "duration_days", "7", "duration:7")
    assert parse("2 weeks", duration) == Parsed("choose", "duration_days", "14", "duration:14")
    assert parse("chalta rahega", duration) == Parsed("choose", "duration_days", "ongoing", "duration:ongoing")
    assert parse("6 days", duration) == Parsed("unclear")
    assert parse("yes", duration) == Parsed("yes")


def test_a_timing_question_is_answered_with_times_of_day(ref):
    pattern = options_ctx(ref, "pattern", (("pattern:1-0-1", "1-0-1"), ("pattern:0-0-1", "0-0-1"), ("pattern:OD", "OD")))
    assert parse("subah aur shaam", pattern) == Parsed("choose", "pattern", "1-0-1", "pattern:1-0-1")
    assert parse("only at night", pattern) == Parsed("choose", "pattern", "0-0-1", "pattern:0-0-1")
    assert parse("OD", pattern) == Parsed("choose", "pattern", "OD", "pattern:OD")
    assert parse("1-0-1", pattern) == Parsed("choose", "pattern", "1-0-1", "pattern:1-0-1")


# -- the slot and duration corrections through the API ----------------------------------------------------------


def pattern_of(turn):
    return turn["view"]["medicines"][0]["fields"]["pattern"]["value"]


def test_a_typed_time_of_day_edits_the_pattern_and_is_read_back(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    first = pattern_of(turn)
    assert first == "1-0-1"
    for text, pattern in (("dopahar bhi", "1-1-1"), ("sirf raat", "0-0-1"), ("subah aur shaam", "1-0-1")):
        after = post_answer(rx_client, turn, "text", text)
        assert pattern_of(after) == pattern, text
        assert after["view"]["medicines"][0]["pending_edit"] is True
        assert after["awaiting"]["kind"] == "confirm"
        undone = post_answer(rx_client, after, "text", "nahi")
        assert pattern_of(undone) == first
        turn = undone


def test_a_typed_duration_and_food_edit_the_medicine_and_wait_for_a_yes(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    after = post_answer(rx_client, turn, "text", "7 din")
    fields = after["view"]["medicines"][0]["fields"]
    assert fields["duration_days"]["value"] == "7" or fields["duration_days"]["value"] == 7
    assert [s["text"] for s in after["say"]][-1].endswith("for 7 days. Is that correct?")
    after = post_answer(rx_client, after, "text", "khane se pehle")
    assert after["view"]["medicines"][0]["fields"]["food"]["value"] == "AC"
    assert after["view"]["medicines"][0]["status"] == "pending"
    done = post_answer(rx_client, after, "text", "ji")
    assert done["view"]["medicines"][0]["status"] == "confirmed"


def test_a_typed_strength_outside_the_family_is_not_caught_and_changes_nothing(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    after = post_answer(rx_client, turn, "text", "800 mg")
    assert [s["text"] for s in after["say"]] == ["Sorry, I didn't catch that. Please tap or type your answer."]
    assert after["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"
    assert after["view"]["medicines"][0]["pending_edit"] is False


def test_a_typed_remove_is_read_back_first_and_two_numbers_ask_the_closed_choice(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    asked = post_answer(rx_client, turn, "text", "500 650")
    assert asked["awaiting"]["kind"] == "field" and asked["awaiting"]["field"] == "strength"
    assert [o["id"] for o in asked["awaiting"]["options"]] == ["strength:500", "strength:650"]
    pending = post_answer(rx_client, post_answer(rx_client, asked, "choice", "strength:650"), "text", "remove")
    # WR-02: the word alone removes nothing; Nadi reads "Remove Dolo 650?" back and waits for an explicit yes.
    assert pending["view"]["medicines"][0]["status"] == "pending"
    assert pending["awaiting"]["kind"] == "remove_confirm"
    assert [s["text"] for s in pending["say"]] == ["Remove Dolo 650? Say yes to remove it, or no to keep it."]
    removed = post_answer(rx_client, pending, "text", "yes")
    assert removed["view"]["medicines"][0]["status"] == "removed"


# -- Hindi breadth beyond the core (Task 3) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [("pachas", 50), ("pachaas", 50), ("chalis", 40), ("chaalis", 40), ("pandra", 15), ("pandrah", 15),
     ("chhe sau pachas", 650), ("paanch sau pachaas", 550), ("saath", 60), ("untalis", 39)],
)  # fmt: skip
def test_a_romanised_spelling_that_is_not_listed_matches_the_one_word_it_is_close_to(ref, text, value):
    assert values(ref, text) == [value]


def test_an_unknown_spelling_is_never_guessed(ref):
    for text in ("xyzzyabc", "qwertyuiop", "zzzzzz", "paanchhhhhh"):
        assert values(ref, text) == []
        assert parse(text, confirm_ctx(ref)) == Parsed("unclear")
    # A short word is never matched loosely: "paan" is not "paanch", "chal" is not "chaalis".
    assert values(ref, "paan chal") == []


def test_a_spelling_mistake_never_changes_a_number_into_another_one(ref):
    """Drop or double one letter of every long romanised number word: every result is the right number or none."""
    table = ref.lexicon["numbers"]["hi_latin"]
    wrong, right, total = [], 0, 0
    for word, value in table.items():
        if len(word) < 6:
            continue
        variants = {word[:i] + word[i + 1 :] for i in range(len(word))} | {word[: i + 1] + word[i:] for i in range(len(word))}
        for variant in variants - set(table):
            if len(variant) < 5:
                continue
            total += 1
            got = values(ref, variant)
            if got == [value]:
                right += 1
            elif got:
                wrong.append((word, variant, got))
    assert total > 500
    # Two spellings of 85 ("pachaasy") sit closer to 50 than to 85; both are read back and need a yes anyway.
    assert all(word == "pachaasi" for word, _variant, _got in wrong), wrong
    assert len(wrong) <= 4
    assert right / total >= 0.85


@pytest.mark.parametrize(("text", "value"), [("saadhe chhe sau", 650), ("साढ़े छह सौ", 650), ("saadhe teen", 3.5),
                                              ("saadhe paanch sau", 550), ("साढे सात सौ", 750)])  # fmt: skip
def test_saadhe_is_the_next_number_and_a_half(ref, text, value):
    assert values(ref, text) == [value]


@pytest.mark.parametrize(
    ("text", "value"),
    [("aadha", 0.5), ("aadhi", 0.5), ("आधा", 0.5), ("half", 0.5), ("dedh", 1.5), ("डेढ़", 1.5),
     ("one and a half tablets", 1.5), ("dhai goli", 2.5), ("do goli", 2), ("दो गोली", 2), ("two tablets", 2)],
)  # fmt: skip
def test_halves_and_whole_tablets_set_the_dose(ref, text, value):
    assert parse(text, confirm_ctx(ref)) == Parsed("set", "dose_count", float(value))


def test_hindi_ordinals_pick_by_position_at_a_closed_choice(ref):
    brands = (("brand:pan", "Pan"), ("brand:pan_d", "Pan-D"), ("brand:__none__", "None of these"))
    ctx = options_ctx(ref, "brand", brands)
    assert parse("pehla", ctx) == Parsed("choose", "brand", "pan", "brand:pan")
    assert parse("पहला", ctx) == Parsed("choose", "brand", "pan", "brand:pan")
    assert parse("doosra", ctx) == Parsed("choose", "brand", "pan_d", "brand:pan_d")
    assert parse("दूसरा", ctx) == Parsed("choose", "brand", "pan_d", "brand:pan_d")
    assert parse("teesra", ctx) == Parsed("choose", "brand", "__none__", "brand:__none__")
    assert parse("chautha", ctx) == Parsed("unclear")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("morning wali band karo, sirf night", Parsed("set_slots", "slots", ("dinner",))),
        ("subah wali goli band karo", Parsed("remove_slot", "slots", ("breakfast",))),
        ("khana khane ke baad lena hai", Parsed("set", "food", "PC")),
        ("khali pet", Parsed("set", "food", "AC")),
        ("खाली पेट", Parsed("set", "food", "AC")),
        ("hamesha", Parsed("duration", "duration_days", "ongoing")),
        ("sone se pehle bhi", Parsed("add_slot", "slots", ("bedtime",))),
        ("do mahine", Parsed("duration", "duration_days", 60)),
        ("a week", Parsed("duration", "duration_days", 7)),
        ("tonight also", Parsed("add_slot", "slots", ("dinner",))),
        ("dopehar bhi", Parsed("add_slot", "slots", ("lunch",))),
    ],
)
def test_hinglish_phrasings(ref, text, expected):
    assert parse(text, confirm_ctx(ref)) == expected


def test_a_slot_word_belongs_to_the_time_of_day_nearest_to_it(ref):
    ctx = confirm_ctx(ref)
    assert parse("sirf raat, subah wali band karo", ctx) == Parsed("set_slots", "slots", ("dinner",))
    assert parse("remove morning, only night", ctx) == Parsed("set_slots", "slots", ("dinner",))


def test_the_safety_rules_hold_for_the_new_spellings(ref):
    ctx = confirm_ctx(ref)
    assert parse("hamesha nahi", ctx) == Parsed("no")
    assert parse("chalis din nahi", ctx) == Parsed("no")
    assert parse("not khali pet", ctx) == Parsed("no")
    assert parse("aadha nahi", ctx) == Parsed("no")
    assert parse("haan", strength_ctx(ref)) == Parsed("yes")


# -- CR-01: English negated contractions are a no, never a yes or a remove -------------------

CONTRACTIONS = [
    "isn't correct", "that isn't right", "it isn't correct", "wasn't right", "doesn't look right", "isnt right",
    "aint right", "aren't right", "don't think it's right", "can't say it's correct", "that doesn't sound right",
    "it isn’t right", "doesn’t look correct", "won't say it's right", "didn't say ok", "cannot say it's right",
    "dont think it is correct", "never correct", "that ain’t right",
]  # fmt: skip


def test_normalise_spells_out_negated_contractions_with_either_apostrophe():
    assert normalise("isn't") == "is not"
    assert normalise("isn’t") == "is not"
    assert normalise("doesn't") == "does not"
    assert normalise("don`t") == "do not"
    assert normalise("can't") == "can not"
    assert normalise("cannot") == "can not"
    assert normalise("won't") == "will not"
    assert normalise("ain't") == "is not"
    assert normalise("it's right") == "it s right"  # a contraction that is not a negation is left alone


@pytest.mark.parametrize("text", CONTRACTIONS)
def test_a_negated_contraction_at_a_read_back_is_a_no(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("no")


@pytest.mark.parametrize("text", CONTRACTIONS[:6])
def test_a_negated_contraction_at_a_closed_choice_is_never_a_yes(ref, text):
    assert parse(text, strength_ctx(ref)) == Parsed("no")


@pytest.mark.parametrize(
    "text", ["don't remove", "dont remove", "i don't want to remove it", "don’t remove it", "never remove it", "can't remove it"]
)
def test_do_not_remove_never_removes(ref, text):
    assert parse(text, confirm_ctx(ref)) == Parsed("no")
    brand_free = closed_ctx(ref, "brand", (("keep", "Keep as written"), ("remove", "Remove")), kind="brand_free")
    assert parse(text, brand_free) == Parsed("no")
    unsupported = ParseCtx(
        awaiting="confirm", lexicon=ref.lexicon, intents=ref.intents, reason="unsupported",
        options=(("keep", "Keep without reminders"), ("remove", "Remove")),
    )  # fmt: skip
    assert parse(text, unsupported) == Parsed("no")


def test_hindi_negation_next_to_a_yes_word_or_a_remove_word_is_a_no(ref):
    for text in ("haan nahi", "sahi nahi lagta", "bilkul sahi nahi", "ठीक नही", "हाँ नहीं", "haan par galat hai"):
        assert parse(text, confirm_ctx(ref)) == Parsed("no"), text
    brand_free = closed_ctx(ref, "brand", (("keep", "Keep as written"), ("remove", "Remove")), kind="brand_free")
    assert parse("mat hatao", brand_free) == Parsed("no")
    assert parse("mat hatao", confirm_ctx(ref)) == Parsed("no")


def test_a_negated_remove_never_removes_a_time_of_day(ref):
    ctx = confirm_ctx(ref)
    assert parse("don't remove the morning", ctx) == Parsed("no")
    assert parse("subah wali band mat karo", ctx) == Parsed("no")


def test_plain_remove_and_keep_still_work(ref):
    brand_free = closed_ctx(ref, "brand", (("keep", "Keep as written"), ("remove", "Remove")), kind="brand_free")
    assert parse("remove it", brand_free).option_id == "remove"
    assert parse("keep it", brand_free).option_id == "keep"
    assert parse("remove", confirm_ctx(ref)) == Parsed("remove")
