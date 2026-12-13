# Nadi's memory, in plain words

Nadi remembers the last three days, and only the health things: a symptom the patient mentioned, whether the caregiver was told,
whether the caregiver has seen it. It uses that for three things.

1. **One follow-up.** On the next call Nadi asks once: "Yesterday you told me about your headache. How are you feeling now?"
   Better gets a glad reply and nothing is raised. Same or worse uses the normal symptom flow (tell the caregiver, then the doctor /
   hospital / no question). If the caregiver already has that note today, Nadi says so instead of making another.
2. **A kinder goodbye.** After a symptom on a call, the call ends with "I have told your caregiver about your headache. Take care."
   instead of a bare goodbye, but only when the note to the caregiver really exists.
3. **Answering "did you tell my son?"** from the same records ("Yes, I told Ravi this morning about your headache." or "I have not
   told anyone about that.").

Technical detail and diagram: [VOICE_OVERVIEW.md](VOICE_OVERVIEW.md) part H and [DATA_MAP.md](DATA_MAP.md). Code: `app/memory.py`.

## What it is built from

No new transcript is stored (`call_turns` still holds meanings, never the patient's words). The memory is computed from rows that
already exist: `alerts`, `activity_events` (the symptom label), `call_turns.intent` and one new table `memory_followups` that only
records that a follow-up was asked.

## Rules

- 0 to 24 hours: fresh. 24 to 72 hours: aging. Older: ignored.
- A follow-up is asked at most once per item and once per call. Never on the re-call, never when the patient speaks first on an
  inbound call, never while calls are stopped or consent is off.
- An urgent alert is followed up only after the caregiver has acknowledged it, and then only with "I hope you are feeling better".
- Every line is a fixed phrase. The symptom name and the time word ("this morning", "yesterday") are slots from
  `data/memory_words.json`. No language model writes any of it.

## Honest limits

- It is **not free-form memory**. Nadi cannot recall what the patient said in her own words, only the symptom label and the alert.
- **72 hours** only. Nothing older is used, and nothing is learnt over weeks.
- **One patient.** Nothing crosses patients; the app has a single patient today.
- It only knows what the readers understood. If a symptom was not recognised, or the family switched feeling notes off and the
  caregiver-view consent is off, there is nothing to remember and Nadi never pretends otherwise.
- The closing line names only symptoms that have an alert row today; if two notes were merged or the family rule hid the feeling
  record, the plain goodbye is used.
- Follow-up answers are read by word lists, so an unusual reply is "unclear" and the call simply moves on.
- Hindi lines and the symptom names in Hindi are author-written and **not native-reviewed**. Symptom tiers are not clinically
  reviewed. There are no recorded Bulbul mp3s for the new lines (they carry slots); with a key they are spoken by Bulbul, without a
  key by the browser voice or as captions.
