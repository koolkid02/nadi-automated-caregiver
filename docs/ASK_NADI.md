# Ask Nadi: what it answers, how, and what it does not

Ask Nadi is the patient's typed (or tapped, or held-mic) question at `/app`. This page says what it answers today, from
what, and what it does when it does not know. It is checked against the code (`app/api/patient_ask.py`, `app/ask/`).
Nadi never diagnoses, never says a food or medicine is safe or unsafe, and no free-form model text reaches the patient
without passing `ask_plan.check_answer`. English and Hindi only. The chat stays text only (the held-mic route
`/api/app/ask-voice` is separate and unchanged).

## How a question is handled (in order)

1. Saved profile (409 without one).
2. Urgent: a warning word (`data/warning_words.json`) or an urgent symptom phrase (`data/event_phrases.json`). The fixed
   108 line and one caregiver alert, nothing else. Never negation-filtered.
3. No saved plan: a line of medicine names goes to the typed flow; otherwise a question the router knows (family message,
   food notes, small talk, feeling, time and date); otherwise the fixed "send a photo" help line.
4. Saved plan: the four original fixed intents (no key only), then the deterministic router `app/ask/router.py`.
5. Only with a key and only when the router returned `unknown`: sarvam-105b with a plan-only prompt behind the PII
   scrubber; its reply is shown only if `ask_plan.check_answer` passes (see "Gaps": this is the one place a model writes
   words).
6. Anything else, in this order (`app/ask/answers.py`, `app/ask/scope.py`, `app/ask/health.py`):
   - **Out of scope** (jokes, news, weather, cricket, a request to act as a doctor such as "should I stop my tablets", rude words;
     lexicon `data/out_of_scope.json`, whole words, one small typo tolerated in long words; health words beat general and rude
     entries, "diagnosis" entries beat health words): a fixed kind redirect (`scope_redirect`, 3 variants; for a doctor's decision
     `scope_doctor`, 3 variants). Only for a doctor's-decision request, and only with caregiver-view consent, an info-level family
     note is written (`scope_doctor_noted`). Nothing else is ever alerted. Third redirect in a row: the kind closer.
   - **Health-related but not understood** (any symptom, medicine reaction, doctor, hospital, pain, injury, feeling-bad words):
     "I'm not sure about that. I've asked your family." and the question goes to the family (alert + family question).
   - **Anything else not understood**: "Sorry, I did not catch that. Can you please tell me again?" (3 rotating variants; the
     first and second time), then the closer "That is alright. You can ask me again any time, or tap a button." Never an alert or
     a family question. An unclear utterance that merely sounds like a question is not health-related.
   An explicit "tell my son ..." is a relay request (step above), never a fallback.

## Coverage table (after this change)

Source: `record` = the patient's saved plan and dose records; `rules` = `data/profile_rules.json` against the family's
saved health notes; `phrase` = fixed line in `data/ask_phrases_{en,hi}.json`; `clock` = app clock in IST;
`relay` = Nadi did not know, the family was told.

| Question type | Intent | Answered from | Notes |
|---|---|---|---|
| "Did I take my morning tablet / today's medicines" | `her_day.took_today` | record: `dose_slots` for today (IST), per meal | "no record yet" when no slot exists; says "taken", "not taken" or "waiting", never advice. `dose_events` is not read (no writer) |
| "What do I take now" | `her_day.which_now` | record: schedule engine via `ask_plan` | the original intent, now with more phrasings |
| "When is my next medicine / next call" | `her_day.next` | record: `upcoming_groups` | |
| "How many tablets are left / when will they finish" | `her_day.stock` | record: `medicines.stock_left / daily_qty` | with no count: says so and tells the family |
| "What is this for / what is this tablet" | `her_medicines.what_for` | record + `drugs.csv` purpose + `purposes_hi.json` | only when the drug's sensitivity is none, else "as advised by your doctor" |
| Before or after food | `her_medicines.food_timing` | record: `medicines.food` | no note: "ask your doctor or pharmacist" |
| How many tablets / how many times a day | `her_medicines.how_many` | record: `slots_json` | SOS and unsupported medicines: "ask your doctor or pharmacist" |
| How long do I take this | `her_medicines.how_long` | record: `ongoing`, `end_date`, `duration_days` | no end date: "ask your doctor" |
| "I missed a dose, what now" | `her_medicines.missed_dose` | phrase | "do not take two together; ask your doctor or pharmacist". No timing advice |
| "Can I eat sweets / pickle / peanuts", "can I take X with this", "with milk" | `food_and_mixing` | rules: `check_meal_text` and `check_medicines` against the saved health notes | a match gives one fixed line ending "Please check with your doctor or pharmacist."; no match: "I don't have information on that. I've asked your family." (relay). Never "safe" |
| "Tell my daughter to call me", "call my son", "ask the doctor about my knee" | `reach_family` | relay: `family_questions` row + an info alert | "I've told your family." Without the caregiver-view consent nothing is written and the reply says Nadi cannot reach the family |
| Feeling or symptom ("my knee hurts", "I feel fine") | `feeling` | phrase, classifier `calls.events` | one line; not recorded here (call-time recording is `calls/events.py`) |
| Greeting | `small_talk.greeting` | phrase (`small_talk.py`) | |
| Thanks, goodbye, how are you | `small_talk.*` | phrase | |
| Time, date | `small_talk.time`, `.date` | clock (IST) | |
| "Who are you" | `small_talk.who` | phrase | "I'm Nadi, an automated assistant." |
| "I'm lonely", "nobody talks to me" | `small_talk.lonely` | phrase + relay | the family is told only when the family's "feeling" switch is on |
| Urgent words | `urgent` | phrase: fixed 108 line + alert | never routed to anything else |
| Everything else | `unknown` | health: relay, otherwise a gentle ask-again | health words: "I'm not sure about that. I've asked your family." (deduped per day per identical question); otherwise "Sorry, I did not catch that..." and nothing is written |

## Before and after

Before (audit of the code as it stood): four fixed intents matched the whole question (which tablet now, next call, repeat
the plan, what is `<medicine>` for); small talk (greeting, health words, "send a photo") only when no plan existed; with a
key a checked model answer; everything else the fixed line "Please ask your doctor or family about that." and nothing was
passed on. The food rules, stock, dose records, time and the family were not reachable from Ask Nadi at all.

## Where the data is

| File | Role |
|---|---|
| `data/ask_intents.json` | the phrase lexicon (English, Hinglish, Devanagari), one list per leaf intent |
| `data/ask_phrases_en.json`, `data/ask_phrases_hi.json` | every fixed line Ask Nadi adds (kept apart from `phrases_*.json`) |
| `data/profile_rules.json` | sourced demo food and medicine rules (via `app/profile_rules.py`) |
| `data/eval/ask_questions.json` | the eval set |

## Matching

`app/ask/router.py`: normalise (`app.rx.utterance.normalise`), then a lexicon phrase matches as a run of words (the longest
run wins; a tie between families goes to a fixed order: family, food, medicines, day, small talk). With no run, a near
match: every word of the phrase must be close to a word of the question (rapidfuzz ratio at least 75 per word, short words
exact), the mean must reach 90, and a different family must lose by at least 3 points, otherwise `unknown`. A wrong answer
is worse than "I'm not sure".

## Reuse from the dose-call path

`app.ask.ask(conn, patient, text, now=..., ref=...)` returns a `Reply` (fixed text, intent, source, bus events) or `None`.
It does not commit. `None` means: urgent words (run the safety path; `app.ask.route(text, ref).intent == "urgent"`), a
bare greeting, or a plan question with no saved plan. Nothing in `app/calls/dose*.py` or `orchestrator.py` calls it yet.

## What is stored

Nothing a patient asks or hears is logged. A question is stored only when Nadi passes it to the family (an unknown
question, or "tell my daughter ..."): one `family_questions` row ("Amma: ...") and one info alert of type
`family_message` (Alerts tab, "Needs you now") with the patient's words as the quote and, for Hindi, an English gloss of
the kind of request (not a translation of the words). Phone and ID numbers are removed first. The answer is never stored.

## Eval

`data/eval/ask_questions.json`, run by `tests/test_ask_eval.py` through the real endpoint (230 questions: English, Hinglish,
Devanagari, typos, speech-to-text style errors, and 32 paraphrases written after the lexicon). Numbers from the last run:

| Intent | Correct / n |
|---|---|
| urgent | 10 / 10 |
| unknown | 21 / 21 |
| food_and_mixing | 28 / 31 |
| feeling | 6 / 6 |
| her_day.which_now | 5 / 5 |
| her_day.next | 11 / 16 |
| her_day.stock | 12 / 14 |
| her_day.took_today | 14 / 17 |
| her_medicines.what_for | 13 / 16 |
| her_medicines.food_timing | 9 / 10 |
| her_medicines.how_long | 8 / 8 |
| her_medicines.how_many | 7 / 7 |
| her_medicines.missed_dose | 9 / 10 |
| reach_family | 17 / 20 |
| small_talk.* | 38 / 40 |
| overall | 207 / 230 (0.900) |

By style: English 93/93, Hinglish 44/44, Devanagari 48/48, typo 9/9, STT-style 4/4, **paraphrase 9/32 (0.28)**. The first
five groups were written by the same author as the lexicon, so they are optimistic. The paraphrase group is the honest
number: phrasings that are not in the lexicon mostly fall to "I'm not sure, I've asked your family".

Hard checks (must be zero, enforced in the test): no urgent question is answered with anything but the warning; no unknown
question is answered from records or rules; no food or mixing question is answered from the plan or from a rule that did not
match (a food question that falls to "I'm not sure" is a miss, not a wrong answer); no question is answered from the wrong
source. Wrong answers in the last run: 0.

## Gaps (not closed)

- Paraphrase coverage is low (28% on the held-out set). Every miss is safe (it is relayed), but a patient who words a
  question freshly is told "I'm not sure". An LLM may classify intent (closed enum, never write the answer) when a key
  exists; that classification step is **not built**.
- With a key, an unrouted plan question can still be answered by the sarvam-105b plan-only writer behind
  `ask_plan.check_answer` (inherited, tested). This is the one place model words can reach the patient. It can be removed
  by deleting step 5 so unknown always relays; it was kept so existing behaviour and tests did not regress. Decision for the user.
- The medicine-name question ("can I take Dolo with this") has no interaction data: it only matches the sourced demo rules
  against the saved health notes, otherwise it says "I don't have information on that" and relays. There is no drug-drug
  interaction source.
- Food and mixing answers say that the saved notes mention something that may matter, plus the check line. They do not name
  the rule's published source to the patient (the source is in `profile_rules.json` and shown to the caregiver on flags).
- `her_day.took_today` reads `dose_slots` only; a day with no calls placed yet says "no record yet", not "not taken".
- Hindi lines are author-written, not native-reviewed. Time says "3:00 PM" in Latin AM/PM in both languages.
- "Doctor" questions are relayed to the family; there is no doctor contact channel (the profile stores a doctor name/phone
  only for the visit summary).
- Not wired into the dose call: no call path calls `app.ask.ask` yet (documented above, owned by another change).
- The feeling reply is one fixed line and nothing is recorded from chat; feelings are recorded only from calls.
- The caregiver card for `family_message` is a small hook in `cg_alerts.js` (`messageCard`); it has no mock in `design/`.
- No real telephony is involved anywhere here.
