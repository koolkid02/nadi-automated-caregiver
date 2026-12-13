"""The one symptom reader: the labelled eval (100% on the urgent tier, 95% overall), negations, and the exact sentences from the field."""

import json
from pathlib import Path

from app import symptoms

DATA = Path("data")
EVAL = json.loads((DATA / "eval" / "symptom_utterances.json").read_text(encoding="utf-8"))["utterances"]


def test_the_glossary_is_big_and_has_both_tiers():
    entries = symptoms.entries(DATA)
    assert len(entries) >= 80
    assert {e.tier for e in entries} == {"urgent", "notify"}


def test_eval_has_at_least_150_sentences_in_every_kind():
    assert len(EVAL) >= 150
    assert {u["lang"] for u in EVAL} >= {"en", "hi", "hinglish", "mixed", "negation", "multi", "none"}


def test_eval_urgent_tier_is_perfect_and_overall_is_at_least_95_percent():
    wrong, urgent_wrong = [], []
    for u in EVAL:
        got = symptoms.tier(u["text"], DATA)
        if got != u["tier"]:
            wrong.append((u["text"], u["tier"], got))
            if u["tier"] == "urgent":
                urgent_wrong.append(u["text"])
    assert urgent_wrong == [], urgent_wrong
    assert len(wrong) / len(EVAL) <= 0.05, wrong[:15]


def test_labelled_ids_are_found_for_the_multi_symptom_sentences():
    for u in EVAL:
        if u["lang"] in ("multi", "mixed") and u.get("ids"):
            assert set(u["ids"]) <= set(symptoms.ids(u["text"], DATA)), u


def test_negations_never_match():
    for u in EVAL:
        if u["lang"] == "negation":
            assert symptoms.find(u["text"], DATA) == [], u["text"]


def test_a_light_typo_still_matches_and_a_different_word_does_not():
    assert symptoms.ids("I have a headachee", DATA) == ["headache"]
    assert symptoms.ids("my head is clear", DATA) == []


def test_the_field_sentences_are_two_symptoms():
    assert {"headache", "shivering"} <= set(symptoms.ids("my head is aching and my hands are shivering", DATA))
    assert {"headache", "shivering"} <= set(symptoms.ids("मेरे सिर में दर्द है और हाथ काँप रहे हैं", DATA))


def test_the_chat_and_ask_readers_use_the_same_glossary():
    from app.calls import events

    assert events.feeling_labels("my head is aching and my hands are shivering", DATA) == ["headache", "shivering"] or {"headache", "shivering"} <= set(events.feeling_labels("my head is aching and my hands are shivering", DATA))
    assert events.feeling_label("sar dard nahi hai", DATA) is None


def test_a_no_to_the_question_does_not_cancel_a_new_symptom_clause():
    from app import symptoms

    assert symptoms.ids("uh No, I am feeling very sick right now.")
    assert symptoms.ids("No, I have a headache")
    assert symptoms.ids("my body is paining")
    assert symptoms.ids("I am very ill")
    # real negations still hold
    assert not symptoms.ids("I have no headache")
    assert not symptoms.ids("no, I am not feeling sick")
    assert not symptoms.ids("I don't have a fever")


def test_a_symptom_told_in_the_past_still_counts():
    from app import symptoms

    for said, expected in (("My head was aching.", "headache"), ("my head was hurting", "headache"), ("my stomach was paining", "stomach_pain"),
                           ("I felt dizzy", "dizzy"), ("my knee was hurting yesterday", "knee_pain"), ("my back is hurting", "back_pain")):
        assert expected in symptoms.ids(said), said
    for said in ("I had no headache", "my head is not aching", "my knee is not hurting"):
        assert not symptoms.ids(said), said
