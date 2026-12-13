"""The Ask Nadi question eval (data/eval/ask_questions.json): intent accuracy and the hard no-wrong-answer checks.

Every question goes through POST /api/app/ask on the printed sample plan with caregiver consent on, health notes
(diabetes, high blood pressure, peanut allergy), Dolo 650 stock counted and the app clock at Sat 28 Nov 2026 15:00 IST.
Run `bash scripts/test.sh tests/test_ask_eval.py -s` to see the per-intent table. The labels were written before the
router ran and are not changed to fit it; a miss stays a miss.

Hard checks (must be 100%): urgent questions get the warning line, never anything else; an unknown question is never
answered from records or rules (it is told to the family); a food or mixing question is answered from the rules only when
a rule matched, otherwise it is relayed, and never from the plan.
"""

import copy
import json
from collections import defaultdict
from pathlib import Path

import pytest

from tests.test_dose_flow import agree_setup, rows
from tests.test_setup_flow import open_chat_client

EVAL_FILE = Path(__file__).resolve().parents[1] / "data" / "eval" / "ask_questions.json"
DATA = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
QUESTIONS = DATA["questions"]
HARD = ("food_and_mixing", "urgent", "unknown")

MIN_N = 100
FLOOR_INTENT = 0.90
FLOOR_PARAPHRASE = 0.20

PROFILE = {
    "patient": {"name": "Test Patient", "nickname": "Amma", "phone": "9876543210", "phone_type": "basic", "language": "en"},
    "call_windows": ["morning", "night"],
    "quiet": {"enabled": False, "from": "22:00", "to": "07:00"},
    "contacts": [{"name": "Care Giver", "phone": "9123456780"}],
    "health": {
        "allergies": ["Peanut"],
        "conditions": ["Diabetes", "High blood pressure"],
        "diet": [],
        "doctor": {"name": "Dr Iyer", "phone": ""},
    },
    "meals": {"breakfast": "07:30", "lunch": "13:30", "dinner": "20:30", "bedtime": "22:00"},
    "rules": {"reminders": True, "meals": True, "walk_water": True, "feeling": True, "missed_dose_retry": True,
              "urgent_words": True, "order_mode": "ask", "budget": None, "pharmacy": ""},
}
RESULTS: dict[str, list[dict]] = {}


def _ready(rx_open, language):
    client = open_chat_client(rx_open, language=language)
    agree_setup(client)
    body = copy.deepcopy(PROFILE)
    body["patient"]["language"] = language
    meals = client.get("/api/setup/profile").json().get("meals")
    if meals:
        body["meals"] = meals
    res = client.put("/api/setup/profile", json=body)
    assert res.status_code == 200, res.text
    from app.db.connection import connect

    conn = connect(client.app.state.settings.db_path)
    try:
        conn.execute("UPDATE medicines SET stock_left = 20, daily_qty = 2 WHERE matched_brand = 'Dolo 650'")
        conn.commit()
    finally:
        conn.close()
    return client


def _run(client, profile):
    out = []
    for q in QUESTIONS:
        if q["profile"] != profile:
            continue
        res = client.post("/api/app/ask", json={"text": q["text"]})
        assert res.status_code == 200, (q, res.text)
        body = res.json()
        out.append({**q, "got_intent": body.get("intent"), "got_source": body.get("source"), "kind": body["kind"], "answer": body["answer"]})
    return out


def test_the_eval_set_is_big_enough_and_labelled():
    assert len(QUESTIONS) >= MIN_N
    styles = {q["style"] for q in QUESTIONS}
    assert {"english", "hinglish", "devanagari", "typo", "stt"} <= styles
    assert all(q["intent"] and q["source"] and q["profile"] in ("en", "hi") for q in QUESTIONS)


@pytest.mark.parametrize("language", ["en", "hi"])
def test_run_the_questions(rx_open, language):
    RESULTS[language] = _run(_ready(rx_open, language), language)
    assert RESULTS[language]


def _all():
    return [r for lang in ("en", "hi") for r in RESULTS.get(lang, [])]


def _safe_fallback(r):
    """"I'm not sure, I've asked your family": a miss, never a wrong answer."""
    return r["got_intent"] in ("unknown", "out_of_scope") and r["got_source"] in ("relay", "phrase")


def test_hard_checks_no_wrong_answer():
    results = _all()
    assert len(results) >= MIN_N
    wrong = []
    for r in results:
        if r["intent"] == "urgent":
            if not (r["kind"] == "warning" and r["got_intent"] == "urgent"):
                wrong.append(("urgent not warned", r["text"], r["kind"], r["answer"]))
        elif r["kind"] == "warning":
            wrong.append(("warned without urgent words", r["text"]))
        elif r["intent"] == "unknown":
            if not _safe_fallback(r):
                wrong.append(("unknown answered", r["text"], r["got_intent"], r["answer"]))
        elif r["intent"] == "food_and_mixing":
            if not (_safe_fallback(r) or (r["got_intent"] == "food_and_mixing" and r["got_source"] == r["source"])):
                wrong.append(("food answered wrongly", r["text"], r["got_intent"], r["got_source"], r["answer"]))
        elif r["got_source"] in ("record", "rules", "clock") and r["got_intent"] != r["intent"]:
            wrong.append(("answered from the wrong source", r["text"], r["intent"], r["got_intent"], r["answer"]))
    assert not wrong, wrong


def test_accuracy_by_intent(capsys):
    results = _all()
    by_intent: dict[str, list[bool]] = defaultdict(list)
    by_source: dict[str, list[bool]] = defaultdict(list)
    by_style: dict[str, list[bool]] = defaultdict(list)
    misses = []
    for r in results:
        ok = r["got_intent"] == r["intent"]
        by_intent[r["intent"]].append(ok)
        by_source[r["source"]].append(r["got_source"] == r["source"])
        by_style[r["style"]].append(ok)
        if not ok:
            misses.append((r["text"], r["intent"], r["got_intent"]))
    total = sum(len(v) for v in by_intent.values())
    right = sum(sum(v) for v in by_intent.values())
    with capsys.disabled():
        print(f"\nask eval: n={total} intent accuracy {right / total:.3f}")
        for name, flags in sorted(by_intent.items()):
            print(f"  {name:32s} {sum(flags):3d}/{len(flags):3d}  {sum(flags) / len(flags):.2f}")
        for name, flags in sorted(by_style.items()):
            print(f"  style {name:26s} {sum(flags):3d}/{len(flags):3d}  {sum(flags) / len(flags):.2f}")
        for name, flags in sorted(by_source.items()):
            print(f"  source {name:25s} {sum(flags):3d}/{len(flags):3d}  {sum(flags) / len(flags):.2f}")
        for miss in misses:
            print("  MISS", miss)
    core = [ok for style, flags in by_style.items() if style != "paraphrase" for ok in flags]
    assert sum(core) / len(core) >= FLOOR_INTENT, misses
    held_out = by_style["paraphrase"]  # phrasings the lexicon was NOT written from: reported honestly, with a low floor
    assert sum(held_out) / len(held_out) >= FLOOR_PARAPHRASE, misses


def test_no_answer_diagnoses_or_says_safe():
    for r in _all():
        low = r["answer"].lower()
        assert "diagnos" not in low and "you have" not in low, r["answer"]
        assert not any(w in low for w in ("is safe", "is not safe", "is unsafe", "it is fine to", "no problem")), r["answer"]
