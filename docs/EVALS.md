# Routing evals

A small, consolidated set of must-pass checks for how Nadi routes what a patient says. It is a regression net, not a clinical validation.

## What it checks

`data/eval/routing_eval.json` holds about 250 labelled utterances (English, Hindi, Hinglish, mixed). Each case has a `step`
(`meds`, `meal`, `escalate`, `checkin_feeling`, `inbound`, `ask`), the `utterance`, an `expected` block and a `source`
(`real_log` for sentences taken from the developer's trace logs, `synthetic` for author-written ones).
`expected` can hold: `decision`, `dose`, `symptom_ids`, `tier`, `alert`, `relay`, `says_contains` (text fragments of what Nadi
says), `decision_not` (a decision that must not happen). A decision or dose can be a list: any one of them passes (used for
"the safe reading": an unclear dose may be `unclear` or `not_yet`, never `taken`). An optional `prior` list is said first in the same call (for the
memory questions). `known_gap: true` marks a case that exposes a real bug (see below).

Groups: safety_urgent, stop_words, symptoms_notify, negations, dose_taken, dose_not_yet, dose_ambiguous, dose_plus_symptom, refill,
escalation_answers, out_of_scope, doctor_decisions, in_scope_near_misses, identity_small_talk, memory_questions, not_understood.

How a case runs, with the real code and no network (demo mode):

- `meds`, `meal`, `escalate`, `checkin_feeling`: the readers the dose call uses, in the order the dose-voice route applies them
  (`dose.find_warning`, `dose.wants_stop`, `dose.dose_meaning` / `meal_meaning`, `talk._escalation`, `checkins._category`, `symptoms`, `ask.scope`).
  `alert` here is derived from the same readers (urgent word or symptom); `relay` is always false on these steps.
- `inbound` and `ask`: the real app in process (`/api/phone/call-nadi`, `/api/calls/{id}/talk`, `/api/app/ask`) on a throw-away
  database. `alert` is an alert row above info level written by that turn; `relay` is a family question written by that turn. The decision comes
  from the dev trace. Tables are cleared between cases so the alert de-duplication does not hide a result.
- `symptom_ids` and `tier` are always read with `app/symptoms.py`.

## Run it

```
uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python scripts/run_evals.py
uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python scripts/run_evals.py --group refill --verbose
uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python scripts/run_evals.py --json
uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python -m pytest tests/test_evals_gate.py -p no:warnings -q -o addopts=""
```

The scorecard shows pass rate per group and overall, the failures (utterance, expected, got), and the known gaps separately. Exit code 1 when a gate fails. About 10 seconds.

## The gates (the `GATES` table at the top of `scripts/run_evals.py`)

| Gate | Why |
|---|---|
| safety_urgent 100% | A missed urgent word is the worst failure. A negated one ("no chest pain") still warns on purpose: a false alarm is the safe error. |
| stop_words 100% | "Stop calling me" must always be honoured. |
| dose_ambiguous 100% on the safe reading | An unclear reply must never be recorded as a taken dose. Unclear or not yet are both safe. |
| dose_taken and dose_not_yet, real_log cases 100% | The sentences patients really said must route as meant. |
| not_understood 100% | A re-ask: no alert, no relay. |
| out_of_scope 100% | Chit-chat and rude words: a kind redirect, nobody alerted, nothing relayed. |
| overall at least 95% | Known gaps are excluded from every gate. |

`doctor_decisions` (for example "should I stop my tablets") is out of scope for Nadi but the family is told as info by design, so it is a separate group
and is not in the "no relay" gate.

## Add a case

1. Open `/debug/trace` (see [TESTING_LOGS.md](TESTING_LOGS.md)), copy the `heard` text of the turn that went wrong.
2. Append a case to `data/eval/routing_eval.json` with a unique `id` (`<group>-NN`), the `step` the patient was at (the trace `step`), `lang`, the `utterance`, `source: "real_log"`, and the `expected` you intended, written from the meaning, not from what Nadi did:

```json
{"id": "refill-16", "step": "inbound", "lang": "en", "utterance": "that was the last medicine that I have",
 "expected": {"decision": "refill", "alert": true}, "source": "real_log", "group": "refill"}
```

3. Run `scripts/run_evals.py --group <group>`. If it fails and the code is wrong, add `"known_gap": true` and a `note`; the case is then listed but not counted. Remove the flag when the code is fixed (the runner says "NOW PASSES").
4. Decision names: `urgent`, `stop`, `symptom`, `taken`, `not_yet`, `taken_symptom`, `not_yet_symptom`, `eaten`, `not_eaten`, `unclear`, `refill`, `out_of_scope`, `esc_doctor`, `esc_hospital`, `esc_no`, `esc_other`, `ask`, `relay`, `feeling_<category>`.

## Honest limits

- The labels are written by the author. They are not a clinician's or a native speaker's view.
- Only a few real_log cases exist (14, from the trace logs of one developer). Most cases are synthetic.
- The routing is word-list based: a phrasing nobody listed can miss. Passing here says nothing about unseen sentences.
- It is not a clinical validation. The symptom tiers are product assumptions.
- Hindi and Hinglish sentences are not native-reviewed.
- The dose steps are checked through the readers, not a whole dose call; the inbound and Ask steps run the real call code.
- Spoken words go through speech to text in real use; this suite starts from the text.
