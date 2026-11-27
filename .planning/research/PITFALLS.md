# Pitfalls Research

**Domain:** Voice-first medication adherence companion for elderly Indian patients (prescription OCR, Indic STT/TTS, deterministic schedule engine, in-process scheduler, hackathon Docker delivery)
**Project:** Nadi
**Researched:** 2026-11-27
**Confidence:** MEDIUM overall. Provider-specific facts (Sarvam, Compose, APScheduler, DPDP dates) were checked against current docs and are HIGH or MEDIUM. Indic-language behaviour, elderly-speech behaviour, and regulatory interpretation are domain reasoning and MEDIUM or LOW. Each pitfall is tagged where it matters.

## How to read this

Three things make Nadi different from a generic reminder app, and most pitfalls below come from them:

1. **Every input is a noisy guess.** The photo is read by a model, the model's output is fuzzy-matched, the caregiver's "haan" is transcribed by STT, and the correction is parsed by an LLM. A wrong guess gives an elderly person a wrong tablet at the wrong time. The confirmation loop is the only real safety net, so most of the work is making that loop hard to rubber-stamp.
2. **Wrong output is worse than no output.** Whenever a component is unsure, the safe behaviour is "ask" or "defer to doctor or pharmacist". Never guess, and never silently fall back to canned data.
3. **Judges run it and the deck is checked against the code.** The Docker fresh-clone path and the deck-versus-code honesty are scored in the same way as features.

Ranked by harm to a patient or to the hackathon outcome (details below):

| Rank | Pitfall | Why it ranks here |
|------|---------|-------------------|
| 1 | P1 Confirmation loop gets rubber-stamped | Safety net fails silently |
| 2 | P2 Strength, unit and notation misreads reach the schedule | Direct dosing harm |
| 3 | P3 Fuzzy match "succeeds" on the wrong drug (strip check is the worst case) | Tells an elder "yes, take this" for the wrong strip |
| 4 | P6 Schedule engine timezone, grouping, end-date and catch-up bugs | Brief rates dose timing errors the highest-harm failure |
| 5 | P17 Fresh-clone `docker compose up` fails | Judges cannot see anything |
| 6 | P20 Demo-mode drift and silent fallback to canned data | Demo lies; live path broken unseen |
| 7 | P21 Deck claims exceed code | Explicit judging criterion |
| 8 | P12 Warning-symptom path is not first and always on | Missed escalation |

---

## Critical Pitfalls

### P1: The read-back confirmation gets rubber-stamped ("haan" to everything)

**What goes wrong:**
The design says "low-confidence fields are asked, never guessed" and "sound-alike pairs are always confirmed". But the caregiver (hurried, or tired) answers "haan" or "aamaa" to six read-backs in a row. STT may also hear noise or Nadi's own TTS as "haan". An OCR error then passes into the schedule with a human "confirmation" attached.

**Why it happens:**
Yes/no questions invite acquiescence. A long monologue ("Medicine 1: Dolo 650, one tablet, morning and night, after food, five days...") is not parsed by the listener. Developers count "the user confirmed" as safety.

**How to avoid:**
- One medicine per turn. Read in a fixed slot order: brand, strength with unit spelled out, how many, when, food, days. Show the same fields on screen next to the photo thumbnail so the caregiver can compare by eye. Audio-only confirmation of a photo is weaker than visual plus audio.
- For risky items, replace yes/no with a closed-choice question that forces a restatement: "Is it 500 or 650? Please say the number." Risky means any of: sound-alike pair, strength not in the `drugs.csv` allowed set, field confidence below threshold, unmatched brand, unusual pattern, non-tablet form.
- Treat answers as slot-fill against a closed set (allowed strengths from `drugs.csv`, allowed patterns). Reject answers outside the set and ask again.
- After any spoken correction, read the changed field back once more ("So Dolo is 500, correct?"). Never let an LLM-parsed edit mutate the JSON without that second read-back.
- Record in the DB which fields were confirmed by restatement versus bare "yes". The eval ("accuracy before and after voice confirmation") then measures something real.
- Always show a final summary screen (typed and visual) before "Confirm → schedule".

**Warning signs:**
Confirming a whole prescription takes under 20 seconds. In testing, a wrong strength injected into a sample goes through. Every sample passes the loop on first try.

**Phase to address:** Phase 2 (design the loop around this). Verify in Phase 4 eval by injecting known extraction errors and counting how many survive the loop.

---

### P2: Strength, unit and notation misreads reach the schedule

**What goes wrong:**
Indian prescriptions are brand-name-only, shorthand-heavy, and often handwritten. Failure modes that matter for the extractor and schedule parser:

- **Strength:** 500 vs 650 (Dolo), 40 vs 80 (telmisartan), 5 vs 50, "0.5" vs "5", and **mg vs mcg** (levothyroxine 25/50/100 mcg; reading "mcg" as "mg" is a 1000x error).
- **Strength fused to the brand:** "Dolo650", "Dolo-650", "T. Dolo 650". Strength can be in the brand token and also in a separate field. These must agree.
- **Brand suffixes change the drug:** -D, -M, -SP, -MR, -AZ, -CV, -DS, -XR/SR/ER/CR, -P, -H, -T, -A. "Pan" and "Pan-D" are different drugs. "Zerodol-P" and "Zerodol-SP" differ.
- **`1-0-1` order:** morning-afternoon-night, with a variant 4-slot `1-1-1-1` and a bedtime form. Also fractions: `½-0-½`, `1-0-1½`, "1/2 tab". Also separators: `1 - 0 - 1`, `1/0/1`, en-dashes.
- **Abbreviations:** OD / QD / OM / ON; BD / BID; TDS / TID; QID / QDS; HS; SOS / PRN; STAT; AC / PC; BBF / ABF; "empty stomach". **OD also means "right eye"** (oculus dexter) on eye-drop prescriptions, and OS means left eye.
- **Durations:** "x 5 days", "x 1 wk", "x 1/12" (one month), "x 2/52" (two weeks), "x 10d", "for 3 months", "continue", or nothing at all.
- **Non-tablet forms:** syrup (5 ml / "1 tsf"), drops, inhaler puffs, insulin units, ointment ("LA" = local application), injection. A schedule engine that assumes "tablets" silently produces "take 2 tablets" for insulin.
- **Frequency the engine cannot represent:** weekly (alendronate; methotrexate is fatal if given daily), alternate days, "q8h", tapering ("1-0-1 x 3d then 0-0-1 x 3d"). **Never fall back to "daily"** for an unrecognised pattern.
- **Prescription date:** caregiver photographs an old prescription (2 weeks ago). "5 days" has already expired. Duration is counted from which date?

**Why it happens:**
LLM extraction normalises and "helpfully" completes illegible text with a plausible drug or strength. Self-reported per-field confidence from an LLM is poorly calibrated. Developers write the parser against clean printed samples.

**How to avoid:**
- Use a **deterministic shorthand parser** (`shorthand.json`) as the source of truth for pattern and food. The vision model only transcribes the raw string ("1-0-1 AC"); the parser interprets it. Anything the parser cannot fully parse becomes "ask the caregiver", never a default.
- **Do not trust model confidence alone.** Compute your own confidence from deterministic checks: brand found in `drugs.csv`, strength in the allowed set for that brand, pattern fully parsed, form supported, duration present. Any failed check forces the restatement path from P1.
- Normalise brand tokens before matching: strip "Tab./T./Cap./Syp./Inj.", punctuation and attached digits; split strength off the brand, then compare with the separate strength field.
- Add an explicit **unsupported** state for: non-oral forms, weekly or alternate-day, tapering, eye/ear/topical. UI and voice say "I can't schedule this one; please ask your doctor or pharmacist." Do not schedule it.
- Read units in full when speaking ("five hundred milligram", "twenty-five microgram"); never send "mg" or "mcg" for TTS to guess.
- Ask for the prescription date when it is missing or older than the duration; count duration from the date the caregiver says the course started.
- Hand-write the schedule test table (see P6) including `OD` as a frequency versus eye-drop context.

**Warning signs:**
The extractor returns confidence 0.95 on a messy sample. Output contains a strength not in `drugs.csv`. An unsupported pattern produces a schedule with no error.

**Phase to address:** Phase 2 (extractor schema, parser, unsupported state). Phase 1 should stub `shorthand.json` with the full notation list so Phase 2 does not discover cases late.

---

### P3: Fuzzy and phonetic matching confidently picks the wrong drug (strip check is the worst case)

**What goes wrong:**
rapidfuzz plus metaphone against a small `drugs.csv` always returns a nearest neighbour, so an unknown brand silently becomes the closest known one. Specific traps:

- **Scorer choice:** `partial_ratio`, `token_set_ratio` and `WRatio` return ~100 when one name is a subset of another, so "Pan" matches "Pan-D" or "Pantop". Use plain `ratio` (or Jaro-Winkler) on normalised names, and require suffix tokens to match exactly.
- **Small-database closed-world effect:** the real world is mostly out-of-vocabulary. The demo CSV covers maybe 50 to 150 brands. Every unknown brand is a potential false positive. You need an explicit "no match" threshold and a "not in my list" path.
- **Metaphone is English-centric** and cannot run on Tamil or Devanagari script at all. If STT returns "டோலோ" or "डोलो", phonetic matching against a Latin `drugs.csv` fails or needs transliteration first (see P8).
- **Look-alike sound-alike (LASA) pairs.** Indian literature identifies identical or near-identical brand names (same generic or different generic) as the largest LASA error source, with combination-drug brand names the most dangerous (antihypertensive and hypoglycemic combinations in a Delhi hospital study). Pairs like metformin/metronidazole, glipizide/glyburide, hydroxyzine/hydralazine, Losec/Lasix are classic examples from the ISMP confused-names lists. Do not seed `sound_alike.csv` from memory; build it from the ISMP confused-drug-name list plus Indian LASA papers and mark each row's source.
- **Strip check amplifier:** the patient reads a brand off a strip; the answer "Yes, morning tablet before breakfast" is the highest-harm output in the product. And `keyterms` bias STT toward this patient's own brand names, so a mis-heard unknown strip is pulled toward a drug that is on the list, creating false "yes" answers.

**Why it happens:**
Fuzzy matching is tuned to maximise recall on the demo samples. The strip check is built as a reuse of the setup matcher.

**How to avoid:**
- Matching tiers: exact normalised match (and strength agrees) is the only tier that may auto-accept. Near matches (ratio in a band) go to restatement. Below the band is "no match; please read it to me".
- Strip check uses the **strictest** tier. Echo back what was heard before answering ("I heard Telma 40. Is that right?"), then answer only on exact match. For anything fuzzy or any sound-alike pair, say: "I'm not sure. Please show it to your chemist." Wording for no match: "I can't find that name on your list; I may have misheard" (not "this is not your medicine").
- Compare strength too (strips of the same brand differ by strength): ask "500 or 650?" from the allowed set.
- Build a **negative test set**: 15 brand names not in `drugs.csv`, plus sound-alike pairs, plus suffix variants. Assert none auto-accept. Check this in CI, not just by eye.
- Record every matcher decision (input, candidates, scores, tier) so mistakes are explainable.

**Warning signs:**
Unknown brand maps to something with score above 80. Adding a drug to the CSV changes the match of an unrelated one. A strip of a drug not on the prescription gets "yes".

**Phase to address:** Phase 2 (matcher, negative test set). Phase 3 (strip check strictness, echo-back).

---

### P4: Duplicate-ingredient check is wrong in both directions

**What goes wrong:**
False negatives: `drugs.csv` lacks an ingredient for one FDC, so Dolo + Combiflam (both paracetamol) passes. Names differ ("paracetamol" vs "acetaminophen", "vitamin D3" vs "cholecalciferol", salts such as diclofenac sodium vs potassium). False positives: legitimate co-prescriptions trigger noise. Also the same brand name can have different compositions across versions and strengths, and brand data goes stale.

**How to avoid:**
- Canonicalise ingredient names in one table (INN as key, synonyms listed). Compare canonical keys only.
- Treat "ingredients unknown" as a visible state ("I don't have the ingredients for this one"), never as "no duplicates".
- Limit the check to a short, curated list of ingredients where duplication is well known (paracetamol, NSAIDs, PPIs, antihypertensive classes) and keep the spoken line exactly as in the brief: caution only, "please confirm with your doctor". No "do not take both", no "stop".
- Add `source` and `verified` columns in `drugs.csv`. Label the app output "sample data, not for clinical use".

**Warning signs:**
A prescription where two of three medicines share an ingredient produces no caution. Caution wording drifts toward advice.

**Phase to address:** Phase 2.

---

### P5: Vision extraction hallucination, image preprocessing, and the Sarvam job model

**What goes wrong:**
- The model fills illegible text with a plausible drug name or strength (see P2). Prompt-level "do not guess" is not enough.
- iPhone and Android photos: EXIF-rotated images read sideways, HEIC may not be accepted, 12 MP files are slow, and EXIF carries GPS coordinates (privacy).
- Prescriptions contain letterhead, doctor registration numbers, stamps, and pharmacy stickers. Clinic name or patient name may be read as a drug.
- **Sarvam Vision** is a document OCR and extraction model; the docs I found say nothing about prescriptions, medicine names or handwriting accuracy (handwriting support is claimed in press coverage of Vision 2.1, not in the API docs). The Document AI API is job-based (create, upload, start, poll, download), accepts PDF/PNG/JPG/ZIP, returns HTML or Markdown in a ZIP with JSON included, is capped at 10 pages per job, and rate-limited to 10 requests per minute. Confidence: MEDIUM (docs partly describe v1.5 while press describes v2.1; verify).
- Untrusted text: a prescription image or a Rx scribble can contain text that looks like instructions. Schema validation, not trust, must gate the output.

**How to avoid:**
- Day-1 of Phase 2: run the three sample images through the live extractor and **record the raw output**. If Sarvam Vision does not give usable per-medicine fields, decide immediately whether to use it as OCR only (text out) and structure with the LLM, or use the fallback vision LLM. Keep the interface so this swap costs hours, not a day.
- Pre-process: apply EXIF orientation then strip EXIF, convert to JPEG, cap the long edge (about 2000 px), reject non-images and oversized files.
- Validate the extractor output with a strict pydantic schema, drop unknown keys, cap list length, and send every medicine through the P2 deterministic checks.
- Cache extraction by image hash so retries and the eval script do not hit the 10 rpm limit; add backoff on 429.
- Show a progress state ("Reading your prescription...") and set an overall timeout. On failure in live mode, go to the typed-entry path. **Never substitute a canned demo extraction for a user's real upload** (see P20).

**Warning signs:**
Extraction latency over 20 s with no UI feedback. Sideways photos return empty. The model returns the clinic name as a medicine.

**Phase to address:** Phase 2.

---

### P6: Schedule engine bugs (timezone, meal mapping, AC/PC, grouping, end dates, catch-up)

**What goes wrong:**
- **Container TZ is UTC.** `datetime.now()` or APScheduler's default local timezone yields UTC, so every dose fires 5 hours 30 minutes off. IST's half-hour offset is not caught by whole-hour tests. `python:3.11-slim` may lack tz data; `zoneinfo` then raises `ZoneInfoNotFoundError` unless the `tzdata` package is installed.
- Naive datetimes stored in SQLite (no timezone type), then compared with aware ones, or "today" derived from UTC date (wrong between 18:30 and 00:00 IST).
- Date arithmetic done on `time` objects: bedtime after midnight, `PC` after a late dinner, or AC 30 min before a 00:15 meal rolls back to the wrong date.
- **Mapping choices are undocumented:** BD means breakfast and dinner? TDS means breakfast, lunch, dinner or every 8 hours? QID means B/L/D/bedtime? What is PC offset (0, 15, 30 min)? What does `1-0-1` with `AC` mean (before breakfast and before dinner)? The brief fixes only AC = 30 minutes before.
- **Conflicting food relations in one group:** a before-food and an after-food medicine due at the same slot grouped into one call and spoken as one instruction.
- **Grouping too wide or too narrow:** exact-time grouping creates several calls within 30 minutes; wide grouping merges AC (07:30) and PC (09:00).
- **End-date off-by-one:** is "5 days" inclusive of the first day; does day 1 count if setup is at 15:00; are doses already past today counted? "Days left" for open-ended courses (null duration) must not crash.
- **Catch-up on startup:** a persistent scheduler that restarts at 23:00 can fire the 08:00 job late ("time for your morning tablet" at night).
- **Circular tests:** tests generated from the code's own output verify nothing.

**How to avoid:**
- One module `clock.py` with `now()` returning aware IST time and used by **everything** (engine, scheduler, dashboard, adherence records). Use `zoneinfo.ZoneInfo("Asia/Kolkata")`; add `tzdata` to requirements; additionally set `TZ=Asia/Kolkata` in compose as belt-and-braces. Store epoch seconds or ISO-8601 with offset; never naive.
- Compute local datetimes with `datetime.combine(date, time, tzinfo)` plus `timedelta`, never time arithmetic.
- Write the mapping spec as a table in the docs and speak it in the confirmation ("morning and night, after food"), so the caregiver sees the interpretation, not just the pattern.
- Group by (time window of N minutes, food relation); never mix before-food and after-food instructions in one sentence.
- Define end date once: the course starts on the day the caregiver confirms (or the prescription date if they say so) and is inclusive; doses that already passed today are marked "not scheduled", not "missed". Document it.
- Handle null duration, SOS (no reminder), and unsupported patterns explicitly.
- **Hand-verified test table** (pattern x food x meal-times x expected instants, in IST) written from the spec before the code. Add: dose count equals pattern count; midnight crossing; custom meal times; a test with UTC system TZ and fixed clock; half-hour offset case.
- Misfire handling: see P7.

**Warning signs:**
Tests pass only when run on the developer's laptop (IST). First dose of a new schedule fires immediately. Dashboard "today" is wrong after 18:30 IST.

**Phase to address:** Phase 2 (engine and tests). Phase 1 (compose TZ, `clock.py` skeleton).

---

### P7: In-process APScheduler: duplicate jobs, reload, persistence, and time travel

**What goes wrong:**
- Each uvicorn worker is a separate process that runs the FastAPI lifespan, so `--workers N` starts N schedulers and every job fires N times. `--preload` does not fix it. `SQLAlchemyJobStore` does **not** coordinate processes (APScheduler 3.x FAQ: sharing a job store across processes causes duplicate or missed runs). `misfire_grace_time` does not prevent duplicates. Confidence: HIGH.
- Images such as tiangolo's `uvicorn-gunicorn-fastapi` default the worker count to the CPU count, so a judge's 10-core laptop runs 10 schedulers. `uvicorn` also reads `WEB_CONCURRENCY`.
- `--reload` or `docker compose watch` restarts register jobs twice or lose in-memory state.
- One job per dose creates stale jobs when the prescription is edited or the patient is removed.
- **Time travel:** APScheduler uses the system wall clock. A virtual clock that only changes `clock.now()` leaves APScheduler firing on real time, or the offset is held in memory and lost on reload.
- Duplicate calls and double-recorded doses ("taken" recorded twice from the dose call and Ask Nadi).

**How to avoid:**
- **Make the scheduler a dumb ticker.** One interval job (every 30 to 60 s) calls an idempotent `process_due(clock.now())` that reads due `dose_events` from SQLite and claims them atomically (`UPDATE ... SET status='calling' WHERE id=? AND status='scheduled'`; proceed only if one row changed). With this, duplicate schedulers, reloads and restarts are harmless, and time travel is just changing the clock offset that the same function reads. This is the single highest-value design decision for this domain.
- Unique constraint on (patient, medicine, slot instant) so regenerating a schedule is idempotent.
- Pin `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]` with one worker and set `WEB_CONCURRENCY=1` in compose. Do not use `--reload` in the compose image (use `develop.watch` with sync+restart if needed, but test that jobs are not duplicated).
- Scheduler settings: `coalesce=True`, `max_instances=1`, small `misfire_grace_time` (about 5 to 10 minutes) so a restart never fires hours-old doses; on startup mark long-overdue events "missed" without calling.
- Persist the virtual clock offset in the DB with an explicit "reset to real time" control and a banner showing virtual time; all timestamps (due, called, confirmed) come from the same clock so the dashboard's "today" is consistent.
- Add a log line at startup (`scheduler started pid=...`) and a test that starts two app instances against one DB and asserts one call per event.
- Time travel exists only when `DEMO_MODE` is on.

**Warning signs:**
The same dose call appears twice in the simulated phone. Calls appear after a restart. Dashboard shows doses "confirmed" at real timestamps but "due" at virtual ones.

**Phase to address:** Phase 1 (clock, ticker skeleton, single-worker CMD). Phase 3 (state machine: scheduled, calling, confirmed, not-yet, recalled, missed).

---

### P8: Indic STT: script, mode, language code, and short-utterance behaviour

**What goes wrong:**
Facts checked against Sarvam docs (HIGH): `keyterms` only work with `saaras:v4` (max 50 terms, 64 characters each, JSON array in one multipart field, bias but do not guarantee). In the default `transcribe` mode English words come out in the native script ("PhonePe" may not stay Latin); `codemix` keeps English in Latin script and Indic in native script. `language_code` omitted or `unknown` triggers auto-detection (returns `language_probability`); a specific code skips detection. REST is capped at 30 seconds. The model is optimised for 8 kHz telephony audio. The docs give no guidance for very short utterances (MEDIUM-LOW for behaviour).

Consequences for Nadi:
- A brand in Tamil or Devanagari script will not match a Latin `drugs.csv`, and Metaphone cannot process it (see P3).
- Auto-detect on a 0.5 s "haan" is a coin toss; wrong detection returns text in the wrong language or script.
- **Polarity depends on the question.** "Did you take it?" - "haan" = taken. "Shall I call again later?" - "haan" = call again. Negative questions ("Haven't you taken it?") flip answers in Hindi and Tamil. Tamil negation is a suffix: "saappitten" (I ate) vs "saappidala" (I did not eat); matching the stem "saappit" accepts both.
- Yes/no vocabulary: haan / ha / haanji / theek hai; aamaa / aama / aamam / seri; nahi / nahin / illa / illai. "Haan" is also a filler at the start of a sentence ("haan, but 650 not 500" = confirm plus correction). "Illa" can mean "not yet".
- Numbers: "paanch sau", "chhe sau pachaas", "dedh" (1.5), "dhai" (2.5), "sadhe paanch" (5.5); Tamil "ainnooru", "aaru nooru aimbadhu", "arai" (half), and Indic digits (௬௫௦, ६५०). STT may emit digits, words, or a mix.
- Elderly speech: soft, slow, hesitant, held far from the mic, regional variants, background TV. Developer-voice tests overstate accuracy.
- **Phantom transcripts:** silence or noise can produce hallucinated text on many ASR systems; "taken" must never be recorded from noise.

**How to avoid:**
- Pass the patient's profile language explicitly (`ta-IN`, `hi-IN`, `en-IN`) rather than `unknown`. Use `codemix` mode for confirmation and strip-check turns so brand names arrive Latin. Pin `model="saaras:v4"`.
- Keyterms: the patient's brand names plus a few high-value tokens (yes/no words are better handled by the phrase layer). Stay within 50 x 64.
- Cap recording length client-side (about 25 s, auto-stop) to stay under the 30 s limit.
- Treat yes/no as intent classes with per-language lists in `phrases_*.json` that include **negative twins** and polarity tied to the question that was asked (record `expected_polarity` in the dialog state). Use negation-aware matching, not substring on a stem. Ask only positive-polarity questions on calls.
- Numbers: one parser per language handling digits, words, Indic numerals and "half/one-and-half". For strength corrections use closed-set slot fill (P1), so "ainnooru" maps to the nearest allowed value.
- Client-side silence check (RMS threshold) before upload; if too quiet, ask again, do not call STT. Require the explicit intent phrase and minimum transcript length before recording a dose as taken; echo back ("I have noted that you took the morning tablets").
- Build a **test audio set** from at least two non-developer voices (family, friends) in Tamil and Hindi, plus the same files downsampled to 8 kHz with noise (`ffmpeg`). Run the 30-utterance intent eval on these, not on clean TTS or your own recordings.

**Warning signs:**
Brand names show up in Tamil script. "haan" transcribes as other words. Yes/no accuracy collapses on telephony-quality audio. A silent recording produces a transcript.

**Phase to address:** Phase 2 (confirmation turns). Phase 3 (dose-call polarity, number parsing, test audio). Phase 4 (eval on real voices).

---

### P9: Browser audio capture and playback break the "phone call" illusion

**What goes wrong:**
- **MediaRecorder format mismatch.** Chrome and Firefox record `audio/webm;codecs=opus`. Safari 14.1 to 18.3 records fragmented MP4/AAC with zero-duration metadata; Safari 18.4+ also supports WebM. Reports of MP4 from Safari coming back as garbage or truncated from some STT services are common (found for Whisper; behaviour with Sarvam is untested). Backend code that infers codec from file extension or passes the full mime type with `;codecs=` can be rejected. Sarvam REST accepts WebM, MP4/M4A, OGG/Opus (per docs), but test it. Some Safari builds deliver zero-byte chunks. Confidence: MEDIUM.
- **Mic requires a secure context.** `getUserMedia` works on `http://localhost` but not on `http://192.168.x.x:8000`. A judge opening the mobile-first UI from a phone over the LAN gets no microphone. (Camera upload through `<input type=file capture>` still works.)
- **Autoplay policy.** A "Nadi is calling" event pushed to the page cannot start audio or `speechSynthesis` without a prior user gesture; the key moment of the demo silently fails.
- **Self-hearing.** The mic picks up Nadi's own TTS from the speaker; the STT transcribes "did you take your tablet" and records a phantom reply.
- **Clipped first syllable.** Recording starts after a latency; "haan" becomes "aan".
- **Background tabs** throttle `setInterval`; screen sleep stops the page.

**How to avoid:**
- Pick the recorder `mimeType` by `MediaRecorder.isTypeSupported` in order (webm/opus, then mp4), send the actual type, and on the server **normalise everything** with ffmpeg to 16 kHz mono WAV before STT (`ffmpeg -i in -ac 1 -ar 16000 -c:a pcm_s16le out.wav`). Install ffmpeg in the image (`apt-get install -y --no-install-recommends ffmpeg`). Log container, codec and duration with ffprobe for failures.
- Use `start(timeslice)` only if Safari tests show empty chunks.
- Make the incoming call a UI with an **Answer** button: the click is the gesture that unlocks audio. Push the event by SSE or WebSocket from the server; do not rely on browser timers.
- Half-duplex: block the mic while TTS plays, play a short beep, then record; enable `echoCancellation` constraints and also test with speakers.
- Start recording slightly before the beep ends, and trim server-side.
- README: say that the mic needs `localhost` or HTTPS; for phone demos use a tunnel (cloudflared or ngrok) or run the browser on the laptop.

**Warning signs:**
Works in Chrome desktop, silent on iPhone. "Call" shows but no audio. Dose recorded as taken without the user speaking.

**Phase to address:** Phase 1 (audio plumbing spike with both formats). Phase 3 (call UI, half-duplex).

---

### P10: TTS: pronunciation of brands, numbers, patterns and times in ta/hi; browser voice gaps

**What goes wrong:**
- **Browser `speechSynthesis` voices come from the OS and load asynchronously** (`voiceschanged`). Hindi is commonly present; Tamil is often missing, especially on desktop Linux and some Android builds, and the API may stay silent or read Tamil text in an English voice. Confidence: MEDIUM (no authoritative platform table found).
- Sending raw `1-0-1`, `13:30`, `½`, `mg/ml`, `650` to TTS: hyphens become "minus" or "to", 24-hour times become "thirteen thirty", "½" is skipped. Mixed-script text ("Dolo 650 சாப்பிடுங்கள்") gets inconsistent number reading.
- Brand names (Telma, Zerodol, Glycomet) get Indian-English or wrong-language pronunciation.
- Bulbul facts (HIGH): `bulbul:v3` is the API default when `model` is omitted while docs now recommend `bulbul:v4-flash`; v3 REST limit is 2500 characters per request; commas are advised for numbers over four digits; `enable_preprocessing` is not supported on v3; a pronunciation dictionary exists for words that mispronounce; docs advise testing without a dictionary first. If you do not pin the model, pre-generated audio and live audio sound like different people.
- Informal register: Tamil "nee" and Hindi "tum" to an elder are rude. Literary Tamil sounds bookish; phone Tamil is spoken-standard.
- Long monologue: reading 6 to 9 medicines at once exceeds an elder's attention; the 2500 char cap is hit for long welcome calls.

**How to avoid:**
- **Never send raw data to TTS.** Build a `speak_*` layer that renders pattern, time, strength, count and units into natural words per language (12-hour time with part of day, "morning and night", "one and a half tablets", "five hundred milligram").
- Put the brand into the template in the form that sounds right per language; test with a pronunciation dictionary only for brands that fail. Keep a `pronunciation` column in `drugs.csv`.
- Pin the Bulbul model and speaker per language in config. Use a slower pace for elderly callers (verify the exact parameter name in current docs).
- Because the demo has a finite set of utterances (3 prescriptions x 3 languages x fixed templates), **pre-generate audio** with Bulbul at dev time and cache by hash of (text, language, speaker, model). Demo mode plays the cached audio; if the hash is missing, fall back to `speechSynthesis` **only when a voice for that language exists**, otherwise show the text with a visible notice ("No Tamil voice on this device"). Add a test that every demo phrase has audio.
- Use honorific forms (neenga / aap), address by relationship ("Amma", "ji"). Have a native Tamil and Hindi speaker read every phrase in `phrases_ta.json` and `phrases_hi.json` before demo; do not ship unreviewed LLM-generated text for safety phrases.
- Chunk speech: welcome call per medicine with pauses and a "say repeat to hear again" cue; keep each TTS request well under the limit.

**Warning signs:**
Tamil demo is silent or in a US accent on a judge's machine. TTS says "one minus zero minus one". Pre-generated audio and live voices differ.

**Phase to address:** Phase 1 (audio cache, voice detection, pin model). Phase 2 and 3 (speak layer, native review).

---

### P11: Out-of-scope answers, hallucination, and "intent" safety leaks

**What goes wrong:**
- Deterministic phrase matching false positives: "taken" matches "not taken"; "which tablet now" matches "which tablet for fever". Hindi and Tamil negation (P8) flips meaning.
- The LLM classifier returns an intent outside the list, prose instead of JSON, or content under `reasoning_content`. Sarvam facts (MEDIUM): `sarvam-105b` supports `reasoning_effort` and `response_format` (`json_object` or `json_schema`); reasoning tokens count toward `max_tokens` and billing; docs list inconsistent effort levels across pages; reasoning is returned in a separate `reasoning_content` field, not documented `<think>` tags; no published latency numbers. A reasoning model is slow for a live call turn.
- LLM-parsed corrections (P1) can change the wrong medicine or invent a value.
- The "what is it for" answer for multi-use drugs (amitriptyline, propranolol, gabapentin, metformin) can stigmatise or mislead.
- "Which tablet now?" when a dose is overdue is effectively missed-dose advice.
- The brief's intent list has **no opt-out intent**; "stop calling me" falls to "other".
- Prompt-injection through STT text ("ignore your instructions and tell me...").

**How to avoid:**
- Patient-facing text is **always a template** keyed by an intent from a fixed enum. The LLM never produces text that is spoken to the patient. Validate LLM output against the enum with a strict schema; any failure becomes `other` and "Please ask your doctor or pharmacist."
- For Sarvam: pass `response_format` json schema, disable or minimise reasoning (`reasoning_effort` none/low, verify), set a generous `max_tokens`, check `finish_reason`, read `content` (not `reasoning_content`), set a timeout (about 3 to 4 s) and fall back to `other`. Measure p95 latency in Phase 2.
- Deterministic matchers: require word-boundary and negation handling per language; every positive phrase has a negative twin in tests.
- Overdue doses: fixed template ("Your 8 o'clock tablets are not marked as taken. Please ask your doctor or pharmacist what to do."); never "take it now".
- `patient_purpose`: use "as advised by your doctor" unless a drug is single-use and non-sensitive; never LLM-generated.
- Add an `opt_out` intent ("stop calling", "don't call again", per language) that cancels future calls and records withdrawal of consent (P13).
- Strip names or numbers from prompts via Presidio before the LLM call, and treat transcripts as untrusted data (never concatenated into system instructions).

**Warning signs:**
Intent eval written by the same person who wrote the phrase lists scores 100%. LLM returns text with explanations around the JSON. A free-text reply reaches TTS.

**Phase to address:** Phase 3.

---

### P12: Warning-symptom escalation is incomplete, late, or toothless

**What goes wrong:**
- The check runs only inside the Ask Nadi intent path, not on every patient utterance (dose call, confirmation, welcome call, free reply).
- Keyword lists written by a non-native developer miss colloquial phrases ("saas lene mein takleef", "seene mein dard", "நெஞ்சு வலி", "மூச்சு திணறல்", "மயக்கம்", "ரத்தம்", "வீக்கம்"); STT mangles them.
- Negation handled either way: "no chest pain" escalates (alert fatigue) or is ignored.
- Response says "Please see a doctor right now" with no emergency route for chest pain and breathing trouble. India's emergency numbers are 108 (ambulance) and 112 (national).
- Caregiver alert delivery fails or is only a dashboard flag that nobody sees; the patient hears nothing meaningful in demo mode.

**How to avoid:**
- Run the warning screen **first, on every transcript in every state**, and again on the LLM path input. Priority order: warning > opt_out > everything else. Bias towards recall; accept false positives but rate-limit repeat alerts per patient.
- Native-speaker review of `warning_words.json` for Tamil and Hindi, including colloquial forms and common STT misspellings. Match with word boundaries on normalised text.
- Spoken response includes the emergency route ("If it is serious, call 108 now") as a design decision to confirm; keep it a script, not advice. Always speak the response to the patient even if the caregiver alert fails.
- Persist the alert (DB row, shown on dashboard with timestamp, unacknowledged state) and, in live mode, notify through the configured provider with retry; in demo mode show it prominently.
- Test: 10 warning utterances per language including negations and mixed code, plus 10 near-misses.

**Warning signs:**
A warning word spoken during a dose call is treated as "other". The alert appears only after refresh.

**Phase to address:** Phase 3.

---

### P13: Consent, DPDP Act, telemedicine and device-regulation framing

**What goes wrong (and what is actually known):**
- **DPDP Act 2023 and Rules 2025 timeline** (MEDIUM): Rules notified 13 November 2025; consent-manager provisions (Rule 4) from 13 November 2026; the main obligations (notice, consent, purpose limitation, erasure, breach notification) from about 13 May 2027 (sources vary between 13 and 14 May; a report of a shorter timeline was unverified). So at hackathon time most DPDP duties are not yet enforceable, **but** the IT Act's SPDI Rules 2011 (medical records and history count as sensitive personal data; written consent and a privacy policy required) remain in force until the DPDP commencement replaces them (my understanding: MEDIUM-LOW; verify). Do not claim "DPDP compliant". Say "designed around DPDP principles".
- **Whose consent?** The brief's single checkbox is ticked by the caregiver for "patient agrees to calls; caregiver may see adherence". That is two different permissions, and the caregiver cannot give the patient's consent generally (DPDP's guardian-consent route is for children and certain persons with disability, not any adult child). Practical position: caregiver ticks "patient has agreed", **and** the welcome call asks the patient to agree and honours a "no".
- **Wrong person answers.** A welcome or dose call that reads medicines to whoever picks up discloses health data (and stigmatised treatments) to family or strangers.
- **Withdrawal and erasure.** No way for the patient to stop calls or for the caregiver to delete the record.
- **Telemedicine Practice Guidelines 2020** (MEDIUM; law-firm summaries, not the primary text): AI/ML platforms are not allowed to counsel patients or prescribe medicines; only a registered medical practitioner may. That supports Nadi's "defer to doctor/pharmacist" design and means no output may look like counselling, dose guidance or a prescription.
- **CDSCO medical-device software** (MEDIUM): CDSCO finalised guidance on Medical Device Software under MDR 2017 (document ref CDSCO/MD/GD/MDSW/01/2026, as reported). Scope is decided by intended use; software for monitoring, alerting or managing a disease is not wellness software; plain medication reminders are a grey zone. Marketing language ("monitors", "ensures adherence", "clinical", "treats") can pull Nadi toward a regulated purpose.
- **TRAI** (LOW; secondary and partly garbled sources): the Third Amendment to TCCCPR (notified 18 September 2026) brings automated and AI voice calls ("A2P") under pre-declaration to the telecom provider; service and transactional calls are meant to use the 160 series. Irrelevant for simulated calls; relevant if the deck claims real calling.

**How to avoid:**
- Store consent as a record: who gave it (caregiver or patient), when, text version, two separate booleans (`patient_agreed_calls`, `caregiver_may_view`). Welcome call begins with "This is an automated assistant calling for [Name]. Is [Name] there?" and discloses nothing medical until yes; then asks for agreement to dose calls.
- Disclose "automated assistant" at the start of **every** call (one short line), not only the welcome.
- Implement the minimum DPDP-flavoured rights: opt-out intent (P11), a "delete this patient" action cascading to schedules, adherence and alerts, and a short plain-language notice in the patient's language.
- Positioning line in README and deck: "reminder and information tool built around the doctor's prescription; gives no medical advice". Avoid diagnosis, monitoring, treatment, clinical-grade or compliance claims.
- Photo deletion on confirmation **and** a TTL cleanup (for abandoned uploads), plus EXIF stripped (P5). Do not log transcripts that contain names or numbers.
- Keep real-world telephony claims out of the deck unless built; if mentioned, say "provider interface; real telephony not part of this demo; would need TRAI A2P and DLT compliance".

**Warning signs:**
Deck says "DPDP compliant", "HIPAA-grade", "clinical", or "calls patients" while calls are simulated. Welcome call lists medicines immediately. No way to stop calls.

**Phase to address:** Phase 2 (consent record, deletion, photo TTL), Phase 3 (disclosure, identity check, opt-out), Phase 4 (README and deck language review).

---

### P14: PII leaves the system through paths Presidio does not cover

**What goes wrong:**
The brief puts Presidio "before any text goes to an external LLM". But (a) the **photo itself** goes to the vision model first and contains patient and doctor names, age, clinic, registration numbers, so Presidio on text does not protect it; (b) the fallback "general vision LLM" may be a non-Indian provider (cross-border transfer of health data); (c) Presidio's default setup downloads `en_core_web_lg` (hundreds of MB) which breaks the build and slows startup; (d) Presidio only knows English NER, so Tamil/Hindi transcripts bypass name detection; (e) logs and the SQLite DB store raw transcripts and phone numbers; (f) HTTP client debug logging prints request headers including the provider key (`api-subscription-key`).

**How to avoid:**
- Be precise in the deck and README: "PII patterns (Aadhaar, PAN, ABHA, mobile) are redacted from text sent to the LLM. The prescription image is sent to the OCR provider and deleted after confirmation." Do not say "no PII leaves".
- Prefer Presidio **pattern recognizers** (Aadhaar with Verhoeff check, PAN, ABHA, mobile regex) with a small spaCy model (`en_core_web_sm`) or no NER; lazy-initialise it only in live mode so demo mode starts fast and works if the import fails. If the fallback vision provider is non-Indian, make it opt-in and say so.
- Phone numbers: store in one place; mask in logs and UI except where needed. Disable debug logging of headers; wrap the HTTP client.
- Never send patient name or phone to the LLM for intent or correction parsing (not needed).

**Warning signs:**
Build downloads hundreds of MB. Phone numbers visible in `docker compose logs`. Deck says "no PII sent".

**Phase to address:** Phase 1 (logging and secrets hygiene, lazy Presidio), Phase 2 (redaction before LLM).

---

### P15: Caregiver/patient data model gaps in the call state machine

**What goes wrong:**
- "Two consecutive missed confirmations": consecutive across all doses or per medicine? Does an unanswered call equal a missed confirmation? What resets the counter?
- Patient says "taken" two hours later via Ask Nadi; the pending dose stays "missed" and the caregiver is still alerted.
- "I took it" with several doses pending: which one?
- Re-call after 15 minutes: scheduled as a separate job and not cancelled when the patient confirms late.
- Escalation spam: every next missed dose re-alerts.
- Doses recorded twice (idempotency).

**How to avoid:**
- Dose event states: `scheduled`, `calling`, `confirmed`, `not_yet`, `recalled`, `missed`, `skipped_unsupported`. Define in one table which transitions are legal. Consecutive means consecutive due slots for that patient with state `missed`; any `confirmed` resets it; one escalation per streak (re-arm on the next confirmation).
- "I took it" confirms the most recent due slot within a window (for example 2 hours) if exactly one is pending; otherwise ask which. Confirmation cancels any pending re-call and escalation for that slot.
- Everything keyed by a unique slot id, so duplicate confirmations are no-ops.
- Record "unanswered" separately from "answered, not yet" so the dashboard distinguishes forgetting from not picking up.

**Warning signs:**
Caregiver alert after the patient confirmed late. Dashboard counts exceed doses due.

**Phase to address:** Phase 3.

---

### P16: Secrets leak through git, the image, logs, or the deck

**What goes wrong:**
- `.env` committed before `.gitignore` existed (history retains it even after deletion).
- `COPY . .` in the Dockerfile copies `.env` into an image layer.
- Key in browser JS (calling Sarvam from the frontend).
- Key in screenshots, demo video, or terminal recordings.
- `.env.example` contains a real value or a placeholder like `your-key-here` that the app treats as a real key.
- Public hosted demo with the real key and no auth: anyone can burn credits through your endpoints.

**How to avoid:**
- First commit contains `.gitignore` with `.env` and `.dockerignore` with `.env`, `.git`, `data/runtime`, `__pycache__`. Run `gitleaks` (or `git log -p | grep -i key`) before making the repo public. If a key was ever committed, **rotate it** (history rewriting is not enough once pushed).
- All provider calls go through the backend; the frontend only knows `/api/...` routes.
- `.env.example` has empty values only. Mode detection treats empty or placeholder as "no key". Read the key with `os.getenv` and log only a boolean ("sarvam key present: yes/no").
- Do not publish a hosted demo with the live key. If you do, add rate limiting and a daily budget cap, and keep real patient data out.
- Review screenshots and terminal output before posting.

**Warning signs:**
`git log --all -p -- .env` returns output. `docker history` shows `.env`. Mode badge says "live" with an `.env.example`-derived key.

**Phase to address:** Phase 1 (first commit), Phase 4 (final leak check).

---

### P17: `docker compose up` fails on a fresh clone

**What goes wrong (concrete causes):**
- **Missing `.env`.** `env_file: required: false` needs Docker Compose 2.24.0 or newer (January 2024); older Docker Desktop, or the legacy `docker-compose` v1, fails with a schema error. The `develop:` section (watch) needs 2.22+. Confidence: HIGH for 2.24.
- **Interpolation**: `${VAR}` values come from the shell or the project `.env`; a missing `.env` silently leaves them unset, producing empty strings that code treats as keys.
- **Binding to 127.0.0.1.** uvicorn's default host is not reachable from outside the container; the app starts but the browser sees nothing.
- **Healthcheck uses `curl`**, which `python:3.11-slim` does not include, so the container is "unhealthy" forever.
- **Named volume masks image data.** Mounting a volume at `/code/data` hides `drugs.csv` and other data files from the image; and because a named volume is only initialised from image content the first time, updated data files in a new image are shadowed by the stale volume. Permission problems: the volume is root-owned while the app runs as a non-root user ("unable to open database file").
- **Platform.** Judges run Apple Silicon (arm64) and Intel (amd64). A `platform: linux/amd64` pin forces emulation on M-series (slow, crashes some builds). Any dependency needing compilation fails in `slim` (no gcc). Alpine breaks wheels for spaCy/numpy/Presidio/audio libraries.
- **Large downloads at build or first run:** spaCy `en_core_web_lg`, HuggingFace models, torch. Slow, fails offline, bloats the image.
- **Line endings.** Shell entrypoints cloned on Windows with CRLF fail with "no such file or directory".
- **Port 8000 busy** on the judge's machine.
- **Files missing from the clone.** `.gitignore` templates often exclude `data/`, `*.csv`, `*.mp3`, `*.jpg`, `*.sqlite`; sample images or `drugs.csv` exist locally but not on GitHub.
- **Cold start slow** (heavy imports) beyond the healthcheck `start_period`.

**How to avoid:**
- Use `environment: - SARVAM_API_KEY=${SARVAM_API_KEY:-}` style interpolation with defaults; it works with and without `.env` and does not need `required: false`. If you also keep `env_file`, document minimum Compose 2.24 in the README and test the failure message.
- `CMD uvicorn ... --host 0.0.0.0`; no entrypoint shell script (or add `.gitattributes` with `*.sh text eol=lf`).
- Healthcheck in Python: `python -c "import urllib.request,sys; urllib.request.urlopen('http://localhost:8000/health')"`, with `start_period: 30s`.
- Mount the volume only at `/code/data/runtime` (SQLite), keep static data elsewhere. In the Dockerfile, create that directory and `chown` it **before** the volume is first used (or run as root for the hackathon); enable SQLite WAL and a busy timeout.
- No `platform:` pin. Base `python:3.11-slim`; pin requirements; prefer packages with manylinux wheels for both architectures; avoid PyAudio, torch and compile-time deps. Build both architectures once with `docker buildx build --platform linux/amd64,linux/arm64` or in CI.
- Image size target under 1 GB; startup under about 20 s.
- **Final test procedure:** clone from the pushed GitHub URL into an empty temp directory (not the working tree), run `docker compose down -v`, `docker compose up --build` with no `.env`, open `localhost:8000`, run the demo flow end to end in demo mode. Check `git ls-files` for sample images, `drugs.csv`, phrase files and cached audio.
- `${APP_PORT:-8000}` mapping; README mentions the variable.

**Warning signs:**
"Works on my machine" because of a leftover volume or local `.env`. `docker compose ps` shows unhealthy. Judge sees an empty Tamil voice list or no samples.

**Phase to address:** Phase 1 (compose, Dockerfile, healthcheck, volume layout). Phase 4 (fresh-clone test from GitHub).

---

### P18: Provider failures are hidden or crash the flow

**What goes wrong:**
No timeouts; a 429, 401 or 5xx during the demo kills the request; STT returns an empty string; a long TTS call blocks the UI; 30 s STT limit exceeded; Document AI rate limit hit by the eval script.

**How to avoid:**
- Provider interface per capability (`Extractor`, `STT`, `TTS`, `LLM`, `Telephony`) with explicit timeouts, one retry with backoff for 429 and 5xx, and a typed error. The UI maps each error to a visible fallback (typed input, text with no audio, retry button).
- Per-capability mode badge (vision, STT, TTS, LLM each "live" or "demo"). A single global "Demo mode" flag hides partial failures.
- Cache by input hash (extraction, TTS audio) to avoid repeated calls and make the demo repeatable.
- Never mix modes silently: see P20.

**Warning signs:**
UI spinner with no end. A single 401 turns every feature off with no message.

**Phase to address:** Phase 1 (interfaces), Phase 2 and 3 (wiring and fallbacks).

---

### P19: Demo mode and live mode share too little, so one rots unseen

**What goes wrong:**
Demo path uses hand-written "ideal" vision JSON, typed confirmations and speechSynthesis; the live path (real extraction, STT, cached TTS) is only exercised the night before. The demo hides the loop's value (extraction is always perfect), the eval's "before/after confirmation" is fiction, and the live path breaks on a field the demo JSON never had.

**How to avoid:**
- The demo extractor returns **recorded real output** from a live Sarvam run on each sample image (store with date and model), validated by the same pydantic schema as live. For the messy sample, keep real extraction errors so the confirmation loop demonstrates its purpose.
- Everything downstream of the interface (matcher, confirmation, schedule, call state machine, dashboard) is the same code in both modes. Only provider adapters differ.
- One end-to-end test that runs the whole flow with fake providers and asserts the same schedule as with the demo adapter; run it in CI or pre-commit.
- Provider contract tests with recorded fixtures for each adapter.
- Run the live path at the end of every phase, not at the end of the project.

**Warning signs:**
Demo JSON has no `confidence` below 0.9. Live mode has never run with a real image. Eval accuracy is 100%.

**Phase to address:** Phase 1 (interfaces, fixtures), Phase 2 (record real outputs), Phase 4 (eval honesty).

---

### P20: Silent fallback to canned data on a real input

**What goes wrong:**
In live mode the vision call fails, so the code "helpfully" returns the pre-computed sample extraction; the caregiver confirms a prescription that is not theirs (or the judge's own photo "reads" as the sample). This also happens with STT failure returning a canned "haan".

**How to avoid:**
- Canned outputs are reachable only when `mode == demo` **and** the input is one of the three known samples (match by image hash). Any other upload in demo mode says "Demo mode: upload one of the sample prescriptions, or add an API key to read your own."
- Live mode failures go to typed entry, never to canned data.
- Mode badge shows the actual per-capability state (P18); a test uploads a non-sample image with no key and asserts the message.

**Warning signs:**
A judge uploads their own photo and sees the sample prescription.

**Phase to address:** Phase 1 and 2.

---

### P21: Deck, README and numbers claim more than the code does

**What goes wrong:**
The brief states the deck is checked against code. Typical overclaims: "reads handwritten prescriptions" (3 self-made images; handwriting may be typed in a script font); "calls patients" (simulated browser phone; real telephony is first on the cut list); "supports Tamil and Hindi" (phrases not native-reviewed; TTS Tamil absent in browser); "PII never leaves" (P14); "DPDP compliant" (P13); "improves adherence" (no study); accuracy percentages from n=3 prescriptions and 30 self-authored utterances; latency measured in demo mode. The problem statistics (1.8% of 500 Delhi outpatients, 75.2% not reading English, 40% understanding dosing frequency) come from `claude/nadi_opd_research.md`, which is **not in this repo**, so they are unverified. Competitor claims ("99DOTS engagement is its weakness") are also unsourced.

**How to avoid:**
- Keep a claims table in `.planning/` as the deck's source: each claim, the file or test that proves it, status. Update at each phase end; freeze it at code freeze.
- Wording rules: "simulated in-browser phone" (not "calls"), "tested on 3 sample prescriptions" with n stated, "intent accuracy on 30 utterances written by us (n=30)", "latency measured on live path, p50/p95, n=...".
- Eval hygiene: write the 30 utterances **before** looking at the phrase lists, or have a second person (ideally a Tamil or Hindi speaker) write them; include negations, code-mixing, and near-miss out-of-scope questions. Report extraction accuracy per field, raw and after confirmation, with real (recorded) extractor outputs.
- Verify each statistic against the primary paper and cite it on the slide, or remove it. Use "reported in" with the source.
- Features cut at the cut-order boundary are removed from the deck the same day.

**Warning signs:**
Slide says something no test covers. Eval prints a single clean percentage with no n.

**Phase to address:** Phase 4 (claims freeze). Update after each phase.

---

### P22: Scope explosion: three languages x many phrases x audio in four days

**What goes wrong:**
Every phrase in `phrases_{ta,hi,en}.json` multiplies by languages, intents, TTS audio, tests and review. Tamil and Hindi quality ends up worse than English; error paths get no tests; Phase 3 overflows.

**How to avoid:**
- Language-first vertical slice: complete English plus one Indic language end to end through setup and a dose call, then add the second. If time is short, the second Indic language gets the dose call and the "other" reply only.
- Templates with slots rather than ever-growing phrase lists; use a shared fixture format so adding a language is data-only.
- Follow the cut order in the brief (real telephony, then caregiver query, then days left) and add: strip check fuzzy path only if the strict path is done.

**Warning signs:**
By end of Phase 2 only English has been through the live path. Phrase files are unreviewed.

**Phase to address:** Roadmap (all phases); check at the start of Phase 3.

---

## Moderate Pitfalls

### M1: `drugs.csv` provenance and licensing

**What goes wrong:** Scraping 1mg, Netmeds or PharmEasy for brand data breaches terms; copying Kaggle datasets with unclear licences; data dictated by voice with mis-transcribed brands or strengths; unverified compositions. The brief says "only publishable data".
**Prevention:** Seed from government sources (National List of Essential Medicines, CDSCO listings) plus hand-curated brands, with a `source` column and a `verified_by` column; keep the set small (50 to 150) and cover the sample prescriptions fully. Spot-check every row used in the demo against a package insert. Add a LICENSE and a data note.
**Phase:** 1 (stub), 2 (cover samples).

### M2: Free-text corrections ("afternoon also", "5 days", "500 not 650") parsed ambiguously

**What goes wrong:** "afternoon also" adds a slot to which medicine? "5 days" for one or all? "500 not 650" mentions two numbers; the second is the new value but the model may swap them. "Skip the second one" is not supported.
**Prevention:** A deterministic parser for the common forms (slot add or remove, strength, days, delete) per language, scoped to "the medicine being read"; the LLM is only a fallback and its output is validated against allowed sets. Always scope to the current medicine; ask "which medicine?" if the utterance names another. Re-read after change (P1). Provide undo and a typed edit fallback.
**Phase:** 2.

### M3: Dose-call UX for elderly users

**What goes wrong:** Long scripts, fast speech, no pause, "press 1" style prompts, no repeat, calling at bedtime when they are asleep, endless re-prompts when there is no response, unknown number labelled spam by caller-ID apps in real life.
**Prevention:** Short turns (under about 15 words each), one question per turn, slow pace, explicit "say repeat to hear again", maximum two re-prompts then mark unanswered, bedtime call at least 15 to 30 minutes before the stated bedtime, caregiver told to save the number (README note for any real-call future).
**Phase:** 3.

### M4: Meal-time defaults wrong for the patient

**What goes wrong:** Defaults (08:00, 13:30, 20:30, 22:00) don't match the patient's routine; elderly patients often eat earlier. AC 30 minutes before 08:00 is 07:30, which may be before they wake.
**Prevention:** Make meal times a required, visible confirmation step in setup; display the resulting times in the schedule summary; include an edit control; spoken welcome call lists actual clock times.
**Phase:** 2.

### M5: SQLite concurrency and migration drift

**What goes wrong:** "database is locked" between request threads and the scheduler tick; a stale volume with an old schema after pulling changes; non-idempotent seeding duplicates demo patients on restart.
**Prevention:** WAL mode, `busy_timeout`, short transactions, one writer path; schema version table with a simple create-if-missing migration; idempotent seed keyed by fixed IDs; test with `docker compose down -v` and without.
**Phase:** 1.

### M6: Dashboard shows misleading adherence

**What goes wrong:** Percentage computed over doses "due" that include future or unsupported ones; virtual-time timestamps mixed with real; "confirmed" counts the patient's self-report only; caregiver reads 100% as "safe".
**Prevention:** Compute from the clock-aware dose events (P7); show counts (confirmed, missed, pending) not just a percentage; label "reported by patient on call"; show alerts above the fold.
**Phase:** 3.

### M7: Strip check expectations beyond what STT can do

**What goes wrong:** Patients read brand names from strips by spelling or mispronouncing; reading off-script characters (Hindi strips in Latin); pill appearance is out of scope but users will ask.
**Prevention:** Echo-back and strict match (P3); a spoken limit ("I can only check the name you read to me, not the tablet itself"); the typed fallback in demo.
**Phase:** 3.

### M8: Cached TTS audio goes stale when text changes

**What goes wrong:** Someone edits a phrase; cached audio still says the old thing; demo audio and on-screen text disagree.
**Prevention:** Key audio by hash of (text, language, speaker, model); a script `scripts/pregen_audio.py` regenerates missing entries; a test fails when any phrase lacks audio.
**Phase:** 1 (key design), 3 (regen before freeze).

---

## Minor Pitfalls

### m1: Presidio and spaCy slow cold start
**What goes wrong:** First request takes 10 s while models load; healthcheck times out.
**Prevention:** Lazy-init in live mode only; set healthcheck `start_period`; warm up in lifespan.

### m2: `version:` key in compose
**What goes wrong:** Obsolete `version` produces a warning on current Compose and confuses judges.
**Prevention:** Omit it.

### m3: Browser tab throttling and screen lock during demo
**What goes wrong:** Timers stall in background tabs; phone locks mid-call.
**Prevention:** Server-push events (SSE); keep the demo tab in front; recorded demo video as backup.

### m4: Images EXIF GPS in the repo
**What goes wrong:** Self-made sample images carry GPS or author metadata and are public.
**Prevention:** Strip EXIF from committed samples; confirm no real patient data (the brief already forbids it).

### m5: Honorific and naming errors
**What goes wrong:** Addressing "Rajamma" as "Rajamma" without "Amma" or "ji" feels disrespectful; gendered verb forms wrong for male patients.
**Prevention:** Patient profile includes salutation and gender; templates for ta/hi use the right forms; native review.

### m6: Mixed script in the UI
**What goes wrong:** Tamil or Hindi fonts missing in the container-served page on some devices.
**Prevention:** Use system fonts that cover Indic scripts or bundle a Noto subset; test on a clean browser profile.

### m7: Time-travel control leaking into live mode
**What goes wrong:** A judge pastes a key and the time-travel button still moves production-like state.
**Prevention:** Show the control only when `DEMO_MODE` is on, and display the virtual clock banner always when offset is non-zero.

---

## Technical Debt Patterns

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| One APScheduler job per dose | Simple to write | Duplicates, stale jobs, hard time travel (P7) | Never; use the ticker plus idempotent claim |
| `datetime.now()` scattered through code | Fast | UTC bugs, no time travel (P6) | Never; always `clock.now()` |
| Trusting LLM confidence | No extra code | Wrong strengths reach the schedule (P2) | Never; use deterministic checks |
| Hand-written ideal demo JSON | Looks clean | Demo and eval are fiction (P19) | Never; record real extractor output |
| LLM generates patient-facing text | More natural | Unverified medical content, hallucination (P11) | Never |
| English-only phrase review | Saves time | Rude or wrong Tamil and Hindi (P10, m5) | Only for non-patient-facing admin text |
| Skipping the negative test set for matching | Saves an hour | False accepts on strip check (P3) | Never for strip check; maybe reduced for setup |
| Single global demo flag | Simple | Hidden partial failures (P18) | Only if per-capability badges are added later (not recommended) |
| Presidio full NLP model | Out-of-box | Big downloads, slow start (P14) | Only if image size and build time are measured and accepted |
| Storing raw transcripts for debugging | Easier debugging | PII exposure, consent scope (P13) | Only in local dev, off by default |

## Integration Gotchas

| Integration | Common Mistake | Correct Approach |
|-------------|----------------|------------------|
| Sarvam STT (`saaras:v4`) | `language_code` unknown on 1-second clips; transcribe mode with Latin brand names; keyterms assumed to guarantee output; clip over 30 s; not pinning model | Explicit language code from profile; `codemix` where brands matter; keyterms as a bias only with a post-match confirmation; client-side cap about 25 s; pin `saaras:v4`; normalise audio with ffmpeg |
| Sarvam TTS (Bulbul) | Model omitted (v3 default vs v4-flash recommended); raw patterns and 24-hour times in text; `enable_preprocessing` assumed on v3; over 2500 chars | Pin model and speaker; render numbers, times, units to words first; use a pronunciation dictionary for failing brands; chunk long scripts; cache audio by hash |
| Sarvam Vision / Document AI | Expecting single synchronous call and medicine-aware output; hitting 10 rpm in eval; unverified handwriting accuracy | Treat as OCR plus structure; job polling with progress UI; cache by image hash; backoff on 429; test on samples day one; keep fallback vision LLM behind the interface |
| Sarvam 105B LLM | Parsing `<think>` tags; low `max_tokens` with reasoning on; using free text; slow reasoning in the call path | `response_format` json schema; reasoning minimal or off; read `content`; check `finish_reason`; strict enum validation; timeout with fallback to "other" |
| Presidio | Default large model; English-only assumption; only text covered | Pattern recognizers plus small model; lazy init; state the image limitation |
| APScheduler | Per-dose jobs; multiple workers; SQLAlchemy job store as coordination; naive timezone | Single interval ticker; one worker; DB-level atomic claim; explicit IST timezone |
| Browser MediaRecorder | Hard-coded `audio/webm`; sending the mime with codecs param; no secure context | `isTypeSupported` ladder; strip params; server-side ffmpeg normalisation; HTTPS or localhost |
| Browser `speechSynthesis` | Assuming `ta-IN` exists; calling `getVoices()` synchronously | Wait for `voiceschanged`; detect language voice; fall back to cached audio or visible text |
| Docker Compose | `env_file required:false` on an old Compose; `curl` healthcheck; volume over data dir | `${VAR:-}` interpolation; Python healthcheck; volume only at `runtime`; document minimum Compose version |
| Exotel or Samvaad (optional) | Real calls without TRAI A2P and DLT setup; unknown caller ID | Keep behind interface; say not built in the deck; never claim real calling |

## Performance Traps

Scale is tiny (one patient in the demo), so performance risk is latency and cold start rather than load.

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| Sequential live calls per turn (STT, then LLM, then TTS) | 6 to 10 s of silence between turns; elder hangs up | Deterministic path first (no LLM), cached TTS for fixed phrases, parallelise where possible, a "one moment" filler | Any live call turn |
| Reasoning LLM in the intent fallback | 5 to 20 s turns | Reasoning off or low; timeout 3 to 4 s; fall back to "other" | Fallback path only |
| Vision job polling | 15 to 40 s extraction | Progress UI, cache by image hash, keep samples pre-recorded in demo | Each upload |
| Heavy imports (spaCy, Presidio) at startup | Healthcheck fails; slow first request | Lazy init; `start_period`; warm up in lifespan | Every container start |
| Large images uploaded unresized | Slow upload, slow OCR | Resize and recompress client or server side | Phone photos over 5 MB |
| Scheduler tick scanning all events | CPU churn | Index on (status, due_at); tick every 30 to 60 s | Over thousands of events (not a demo concern) |
| Eval script hitting rate limits | 429 mid-run | Cache and backoff; run overnight if needed | 10 rpm Document AI limit |

## Security Mistakes

| Mistake | Risk | Prevention |
|---------|------|------------|
| Dashboard and API with no auth on a public URL | Anyone reads patient data or burns provider credits | Local-only for judging; if hosted, auth plus rate limit plus budget cap; fake data only |
| Patient IDs sequential in URLs | Enumerating other patients | Random UUIDs; caregiver access token per patient |
| Medical text in logs | PII in `docker compose logs` | Log ids and states, not transcripts or names |
| Uploaded image served back or kept | Health data retention beyond the stated purpose | Delete on confirmation; TTL cleanup; no static serving of uploads |
| File upload not validated | Oversized or malformed files, path traversal | Content-type sniffing, size cap, random filenames, store outside web root |
| LLM prompt injection via transcript | Wrong intent or leaked prompt | Strict schema output, templated replies, no tools, transcripts as data only |
| Secrets in image or git | Key theft | P16 controls |
| Caller identity assumed | Medicines disclosed to the wrong person | Identity check before disclosure (P13) |
| Real patient prescriptions in repo or tests | Privacy breach, breaks the stated rule | Only the 3 self-made images; strip EXIF |

## UX Pitfalls

| Pitfall | User Impact | Better Approach |
|---------|-------------|-----------------|
| Read all medicines in one monologue | Caregiver stops listening, says "haan" | One medicine per turn, matching on-screen card (P1) |
| Audio-only confirmation | Misses visual comparison with the photo | Show the photo thumbnail next to extracted fields |
| Yes/no for risky fields | Rubber-stamping | Closed-choice restatement |
| No visible mic state | User speaks when not recording, or stays silent | Clear "listening" indicator, beep, countdown |
| Silent failure of Tamil voice | Judge hears nothing | Visible "no Tamil voice" notice and cached audio |
| Mode unclear | Judge thinks live features work, or vice versa | Per-capability badge, honest labels |
| Overdue dose answered with "take now" | Medical advice | Fixed deferral template |
| Medicine names read in script the patient cannot recognise | Patient cannot match to the strip | Use the brand as printed on the strip, plus the plain purpose or colour only if verified |
| Calls with no pause or repeat | Elder loses the thread | Short turns, "say repeat", slow pace |
| Alert only as a dashboard flag | Caregiver misses it | Dashboard alert plus (live) notification, unacknowledged state |

## "Looks Done But Isn't" Checklist

- [ ] **Schedule engine:** often missing IST handling under UTC container; verify tests pass with `TZ=UTC` and a fixed clock, and with half-hour offset.
- [ ] **Schedule engine:** often missing unsupported patterns; verify weekly, alternate-day, tapering and syrup/insulin inputs produce "can't schedule", not a daily schedule.
- [ ] **Confirmation loop:** often missing a second read-back after a correction; verify an injected wrong strength is caught.
- [ ] **Matching:** often missing negative tests; verify 15 unknown brands never auto-accept and sound-alike pairs always ask.
- [ ] **Strip check:** often missing echo-back; verify an unknown strip never gets "yes".
- [ ] **STT:** often missing negation twins; verify "didn't take", "not yet", Tamil "-ala" forms.
- [ ] **STT:** often missing silence guard; verify silent audio never records a dose.
- [ ] **Audio:** often missing Safari or iOS path; verify the whole flow on an iPhone via HTTPS tunnel.
- [ ] **Autoplay:** often missing an Answer gesture; verify the incoming call plays audio on a fresh page load.
- [ ] **Tamil voice:** often missing on judge devices; verify the notice and cached-audio path with browser voices disabled.
- [ ] **Scheduler:** often missing single-instance proof; verify two instances against one DB produce one call per slot.
- [ ] **Time travel:** often missing persisted offset and consistent timestamps; verify restart and dashboard "today".
- [ ] **Warning symptoms:** often missing coverage outside Ask Nadi; verify a warning word during a dose call escalates.
- [ ] **Opt-out:** often missing entirely; verify "stop calling me" in each language cancels future calls.
- [ ] **Consent:** often a single merged checkbox; verify two stored booleans and the patient's yes on the welcome call.
- [ ] **Photo deletion:** often missing for abandoned uploads; verify TTL cleanup and no file after confirmation.
- [ ] **Docker:** often only tested from a dirty working tree; verify fresh clone from GitHub with no `.env`, no volume, on both arm64 and amd64 (or at minimum your arch and a second machine).
- [ ] **Repo:** often missing sample files due to `.gitignore`; verify `git ls-files` lists images, CSV, phrases, audio.
- [ ] **Secrets:** often a key in history; verify gitleaks and `docker history`.
- [ ] **Eval:** often self-graded; verify utterances written independently, n and provenance stated, live-path latency.
- [ ] **Deck:** often claims beyond code; verify each claim against the claims table.

## Recovery Strategies

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| Wrong strength found late (P2) | LOW | Fix parser or allowed set, add the case to the test table, re-record sample output |
| Fuzzy false accepts (P3) | MEDIUM | Tighten scorer and thresholds, add negative cases, re-run eval |
| Duplicate scheduler (P7) | LOW if ticker design, HIGH if per-dose jobs | Move to ticker with atomic claim; add unique constraint |
| Timezone bug (P6) | MEDIUM | Introduce `clock.py`, replace all `now()` calls, add `tzdata`, rerun tests under UTC |
| Docker fresh clone fails (P17) | LOW to MEDIUM | Reproduce on clean clone, fix the specific cause (host binding, healthcheck, volume, Compose version), re-test from GitHub |
| Key committed (P16) | HIGH | Rotate the key immediately, then clean history; do not rely on deleting the file |
| Deck overclaim found at freeze (P21) | LOW | Edit the slide to match the code; never patch code to match the slide in the last hours |
| Tamil audio unavailable on demo device (P10) | LOW | Use cached Bulbul audio, show text, record a backup video |
| STT format failure on Safari (P9) | LOW to MEDIUM | Normalise with ffmpeg; as a last resort restrict the demo to Chrome and say so |
| Sarvam Vision unusable on prescriptions (P5) | MEDIUM | Switch the extractor adapter to the fallback vision LLM; keep recorded outputs |

## Pitfall-to-Phase Mapping

Phases: 1 Skeleton + demo mode, 2 Setup flow, 3 Calls + Ask Nadi + dashboard, 4 Ship and eval.

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| P1 Rubber-stamped confirmation | 2 | Injected-error test: wrong strength does not survive; restatement used for risky fields |
| P2 Strength, unit, notation misreads | 2 (stub list in 1) | Notation test table; unsupported forms produce "can't schedule" |
| P3 Fuzzy false positives, strip check | 2 and 3 | Negative set of 15 unknown brands and sound-alike pairs never auto-accept |
| P4 Duplicate-ingredient check | 2 | FDC pair test; unknown ingredients shown as unknown |
| P5 Vision hallucination and job model | 2 | Day-one live run on the three samples; schema validation; image preprocessing tests |
| P6 Schedule engine bugs | 1 (clock) and 2 (engine) | Hand-verified table passes under `TZ=UTC` and fixed clock |
| P7 Scheduler duplicates and time travel | 1 and 3 | Two-instance test; restart does not fire stale doses; offset persists |
| P8 Indic STT behaviour | 2 and 3 (eval in 4) | Test audio from two non-developer voices at 8 kHz; negation twins pass |
| P9 Browser audio and secure context | 1 and 3 | Chrome and iPhone Safari run; Answer gesture; silence guard |
| P10 TTS pronunciation and voice gaps | 1, 2, 3 | Native speaker review; every demo phrase has cached audio; no-voice notice |
| P11 Intent safety, LLM leaks | 3 | Intent eval with negations; LLM output enum validation; no free text reaches TTS |
| P12 Warning-symptom escalation | 3 | Warning words in all states, with near-misses |
| P13 Consent and regulatory framing | 2, 3, 4 | Consent record, identity check, opt-out, deletion; deck wording review |
| P14 PII paths and Presidio | 1 and 2 | Log inspection; build size; deck wording |
| P15 Call state machine | 3 | Late confirmation cancels escalation; duplicate confirmations are no-ops |
| P16 Secrets | 1 and 4 | gitleaks; `docker history`; fresh clone |
| P17 Docker fresh clone | 1 and 4 | Clean clone from GitHub, no `.env`, no volume |
| P18 Provider failure handling | 1, 2, 3 | Forced 401, 429, timeout tests show a visible fallback |
| P19 Demo and live drift | 1, 2, 4 | One end-to-end test with fake and demo adapters; recorded real outputs |
| P20 Silent canned fallback | 1 and 2 | Non-sample upload with no key shows the explicit message |
| P21 Deck overclaims | 4 (maintain from 1) | Claims table reconciled at freeze |
| P22 Scope explosion | All; checkpoint at start of 3 | English plus one Indic language complete before the second |

## Phase-Specific Warnings

| Phase | Topic | Likely Pitfall | Mitigation |
|-------|-------|----------------|------------|
| 1 | Compose and Dockerfile | Host binding, healthcheck, volume, Compose version, platform pin (P17) | Checklist above; test from a clean clone at the end of day one |
| 1 | Skeleton | `datetime.now()` and per-dose jobs creep in (P6, P7) | Create `clock.py` and the ticker first |
| 1 | Demo mode | Hand-written ideal data (P19) | Record live output as soon as keys are tested (start of Phase 2 at the latest) |
| 1 | Secrets | `.env` before `.gitignore` (P16) | First commit contains ignore files |
| 2 | Extraction | Hallucinated strengths, Sarvam Vision fit (P2, P5) | Day-one test on samples; deterministic parser; fallback adapter ready |
| 2 | Matching | Partial-ratio false positives (P3) | Plain ratio; negative test set |
| 2 | Confirmation loop | Rubber-stamping, ambiguous corrections (P1, M2) | One medicine per turn; closed-set slots; second read-back |
| 2 | Schedule engine | Mapping ambiguity, end date, timezone (P6) | Written spec plus hand-verified tests before code |
| 2 | Consent | Single checkbox (P13) | Two booleans plus patient agreement on welcome call |
| 3 | Calls | Autoplay, self-hearing, polarity (P8, P9) | Answer button, half-duplex, question-bound polarity |
| 3 | Ask Nadi | Negation, strip check false yes, overdue advice (P3, P11) | Negative twins, strict tier, deferral template |
| 3 | Warning symptoms | Only in one path (P12) | Screen first on every transcript |
| 3 | State machine | Late confirmation, spam (P15) | Legal-transition table, unique slot ids |
| 4 | Eval | Self-authored test, n=3 (P21) | Independent utterances; state n and provenance; live latency |
| 4 | Ship | Missing files in clone, deck overclaims (P17, P21) | Fresh clone from GitHub; claims table |

## Sources

Verified in this session (confidence in brackets):

- Sarvam Saaras v4 model page and keyterms guide: docs.sarvam.ai/api/api-guides-tutorials/models/saaras.md, docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/keyterms.md [HIGH: keyterms scope and limits, language codes, modes, 30 s REST limit, 8 kHz optimisation, audio formats]
- Sarvam STT overview and audio format support (WAV, MP3, AAC, OGG, OPUS, FLAC, MP4/M4A, AMR, WebM; PCM needs codec and 16 kHz) [HIGH]
- Sarvam Bulbul model, best-practices and pronunciation-dictionary docs: docs.sarvam.ai/api/getting-started/models/bulbul, docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/pronunciation-dictionary [HIGH for v3 limit 2500 chars and `enable_preprocessing` v2-only; MEDIUM for version recommendations because pages disagree]
- Sarvam Vision and Document AI docs: docs.sarvam.ai/api/getting-started/models/sarvam-vision.md, docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview.md; Sarvam Vision 2.1 blog [MEDIUM: limits and output formats; handwriting and prescription accuracy not documented]
- Sarvam chat completions and reasoning-effort docs: docs.sarvam.ai/api/api-guides-tutorials/chat-completion/how-to/adjust-the-models-thinking-level [MEDIUM: pages inconsistent on effort levels]
- APScheduler FAQ (shared job store across processes) and FastAPI discussions on multiple workers duplicating jobs: apscheduler.readthedocs.io/en/3.x/faq.html; github.com/tiangolo/fastapi/discussions/10603; github.com/tiangolo/uvicorn-gunicorn-fastapi-docker/issues/227 [HIGH for mechanism, MEDIUM for fixes (community posts)]
- Docker Compose `env_file` `required` attribute (2.24.0) and interpolation behaviour: docs.docker.com/compose/how-tos/environment-variables/ [HIGH]
- MediaRecorder cross-browser behaviour (Safari MP4/AAC, Chrome WebM/Opus, duration metadata, empty chunks): OpenAI community threads on Safari audio; addpipe.com blog on MP4/WebM duration; WebKit bug tracker [MEDIUM: Whisper-specific reports, not Sarvam]
- Web Speech `speechSynthesis` voices are OS-provided and async; Tamil availability inconsistent: readium.org/speech/docs/WebSpeech.html and community reports [MEDIUM-LOW: no authoritative per-platform table]
- DPDP Rules 2025 notification and phased timeline (13 Nov 2025; consent managers 13 Nov 2026; main obligations about 13 May 2027): yourstory.com, tribuneindia.com, azbpartners.com, legal500.com, chambers.com summaries [MEDIUM: secondary sources, dates vary by a day]
- CDSCO Medical Device Software guidance under MDR 2017 (CDSCO/MD/GD/MDSW/01/2026) and intended-use test: cdsco.gov.in guidance PDF; india-briefing.com; nishithdesai.com; emergobyul.com [MEDIUM: medication reminders not addressed specifically]
- TRAI Third Amendment to TCCCPR (18 Sep 2026, A2P and AI calls, 160 series): trai.gov.in Regulation 18092026, barandbench.com, policyedge.in [LOW: secondary and partly garbled; verify before any telephony claim]
- Telemedicine Practice Guidelines 2020 (AI/ML platforms may not counsel or prescribe): conventuslaw.com, foxmandal.in, khaitanco.com summaries; MoHFW PDF not opened [MEDIUM]
- Indian LASA evidence: Lancet Regional Health Southeast Asia 2024 (Neelakantan et al.) via South First summary; 2007 Delhi hospital study (Int J Risk Saf Med); Andhra Pradesh and Maharashtra prescription studies [MEDIUM: abstracts and news summaries; full text not read]

Domain reasoning not verified against a source (treat as MEDIUM-LOW and verify during the relevant phase):

- Indic yes/no, negation and number-word behaviour in STT (Tamil `-ala` negation, Hindi "dedh/dhai", Tamil "ainnooru"); elderly speech degradation; phantom transcripts on silence.
- Prescription notation catalogue (OD as right eye, x 1/12 notation, BBF/ABF, weekly methotrexate hazard).
- IT Act SPDI Rules continuing until DPDP commencement.
- rapidfuzz scorer behaviour on subset names (known library behaviour; reproduce with the sample CSV).
- Docker named-volume initialisation and ownership semantics; slim image lacks `curl`; `tzdata` availability.
- Brief's problem statistics come from `claude/nadi_opd_research.md`, which is not in the repo [UNVERIFIED].

---
*Pitfalls research for: voice-first medication adherence companion for elderly Indian patients (Nadi)*
*Researched: 2026-11-27*
