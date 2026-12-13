# Nadi

**The prescription that talks: it calls you when it's time, and answers when you ask — in your language.**

Built for the Wispr Flow hackathon.

Nadi is a voice medicine companion for elderly Indian patients and their caregivers. A caregiver photographs the prescription, Nadi reads every medicine back and takes corrections, and a dose schedule comes out. Nadi then calls the patient at dose times, listens for "taken", raises an alert for the caregiver when doses are missed, and answers questions about the saved plan.

## What is real and what is simulated

- The phone is simulated in the browser (an incoming-call screen). No real phone call is placed.
- Demo mode (no key) uses recorded Bulbul audio for fixed lines and hand-written sample fixtures, not model output.
- The Sarvam vision, speech-to-text and LLM paths were built to the documentation and tested with fakes. They have been checked against the live services only if `data/eval/RESULTS.md` says "mode: live".
- Tamil, Kannada and real telephony are not built. English and Hindi are the two languages.

## Run it

You need Docker. No API key and no environment file are needed.

```
docker compose up --build
```

The app is on port 8000 by default (`APP_PORT` changes the host port). The port is bound to all interfaces by default so the app opens by IP or domain. Set `APP_BIND=127.0.0.1` in `.env` to keep it on your own machine.

1. Open http://localhost:8000/app. With no profile saved the screen says "Nadi is not set up yet. Please ask your family to register you first." and shows a link, "Family: open setup".
2. Follow that link (or open http://localhost:8000/setup). The caregiver setup has four steps: (1) about the patient, health notes, call times, alert contacts and meal times; (2) the prescription (photo, upload, a sample in demo mode, or typed); (3) Nadi reads each medicine aloud and you confirm by voice or typing, then save and enter the tablets in stock; (4) the family rules and a welcome call. Without a Sarvam key, photo reading says so and offers the sample prescriptions.
3. Open http://localhost:8000/app. This is the patient's chat. The caregiver app screens are `/` (Alerts), `/medicines`, `/activity` and `/visit-prep`. The older caregiver pages are `/legacy`, `/caregiver` and `/dashboard`; `/setup` is the four-step setup.

With a key, put it in a local `.env` (copy `.env.example`) and run the same command. The page badge then says which capabilities are live.

## Try the demo

Steps 1 to 9 below follow the walk that `scripts/smoke.sh` proves on every run, using the labels the app shows.

1. Open `/`. Nadi greets you by name: "Namaste {name}, this is Nadi. You went to the doctor, right? Please send me a photo of your prescription."
2. Tap "Use a sample prescription", then "Use sample: Printed" (or "Neat handwriting", or "Messy handwriting"). Without a key a photo upload cannot be read, so the samples are the way in. A sample is a hand-written fixture, labelled "Hand-written fixture (not recorded output)".
3. Nadi asks only what it needs to save the plan, as plain questions with plain chips. Tap a chip for each question until Nadi says it is calling you.
4. A full-screen "Nadi is calling" appears. Tap "Answer". Nadi says it is an automated assistant and asks whether it can help set up reminders: tap "Yes". Then tap a time for each of breakfast, lunch, dinner and bedtime, hear the plan, and tap "Yes". The thread then shows the saved plan ("Here is your plan:").
5. Open the "Demo" menu in the header and tap "Next slot". The app clock jumps to the next dose time and a dose call rings.
6. Tap "Answer". After-meal calls open with a greeting and "Did you have your lunch?": tap "Eaten". Then Nadi names the medicines and asks "Did you take your after-lunch medicines?": tap "Taken". Nadi says "Thank you." (on the last call of the day, "Thank you. Good night!"). A before-meal call goes straight to the medicine question.
7. In the Demo menu open "Dashboard". Today's doses shows "Confirmed by patient on call".
8. Back on `/`, tap "Which tablet now?", "When is my next call?" or "Repeat the plan", or type a question such as "what is Dolo 650 for". Typing "hi" gets a greeting; text that is not about medicines gets a short nudge.
9. Type "I have chest pain". Nadi answers with the fixed warning line and the 108 emergency number, and the Dashboard Alerts card shows a "Warning sign" alert with an "Acknowledge" button.

The simulated phone: open http://localhost:8000/phone. It is a 390 px phone frame (lock screen, incoming call with a synthesized ringtone, the call, a call-ended screen, missed calls) and it never places a real call. Tap once on the page to enable sound (browsers block it until then). Beside the phone, "Demo controls" make a call ring on request: "Ring now" moves the demo clock to the next scheduled dose call and rings it (with no schedule it rings a test call; if the welcome call has not recorded consent yet it says so and offers "Start the welcome call"), "Skip 15 minutes" moves the clock on, "Show clock" shows the app clock, and "Reset clock to real time" puts the demo clock back to real time (it only moves the clock and deletes nothing; calls still ringing from the shifted time are ended). If calls cannot ring (no consent, reminders off, quiet hours, stopped by the patient, another call in progress) the panel shows the exact reason. A call nobody accepts within 30 seconds becomes a missed-call notification with Call back.

What you will and will not hear without a key: fixed lines (the setup call and dose call scripts, readbacks) play committed Bulbul recordings. Anything else is spoken by your browser's own voice, or shown as a caption only when the browser has no voice for the language. The greeting is browser-voiced or caption-only. Without a key dose calls use taps; the microphone says "Voice isn't available in demo mode — please type or tap." With a key, dose calls listen by themselves after Nadi speaks and end on a short silence.

## Demo versus live

| Capability | Demo (no key) | Live (key set) |
|------------|---------------|----------------|
| Vision | Sample prescriptions: recorded output where it exists, otherwise hand-written fixtures (not recorded output) | Sarvam Document AI (the photo itself is sent as it is, not scrubbed) |
| Speech-to-text | Tap replies; voice is not transcribed | Sarvam Saaras v4 |
| Text-to-speech | Pre-recorded Bulbul audio, else browser voice | Sarvam Bulbul (cached) |
| LLM | Off: fixed phrases only | Sarvam-105B (correction fallback and plan questions; personal details removed from the text it receives) |

## Environment variables

All fourteen are in `.env.example`. Empty means "not set".

| Variable | Default | Meaning | Read by |
|----------|---------|---------|---------|
| `SARVAM_API_KEY` | empty | Switches the four capabilities from demo to live. Never logged or returned. | `app/config.py`, Compose |
| `APP_PORT` | `8000` | Host port the app is published on (the container listens on 8000) | `docker-compose.yml` |
| `APP_BIND` | `0.0.0.0` | Host address the port is bound to | `docker-compose.yml` |
| `NADI_ENABLE_PROBE` | `false` | `true` enables the `/probe` developer page | `app/config.py`, Compose |
| `NADI_DEBUG_VOICE` | empty | Temporary, local only: `1` adds the first 40 characters of a spoken answer's transcript to the voice routes' log line (otherwise only its length, language and script) | `app/stt_answer.py`, Compose |
| `NADI_DEBUG_TRACE` | empty | **DEV ONLY, records patient words.** `1` writes one readable record per patient turn of every call type and Ask Nadi to `data/runtime/debug_trace.log` and serves `/debug/trace` (404 when off). See [docs/TESTING_LOGS.md](docs/TESTING_LOGS.md). Never stored in the database | `app/debug_trace.py`, Compose |
| `ALLOWED_HOSTS` | `*` (any) | Extra Host names, comma-separated, for a tunnel such as `*.trycloudflare.com` | `app/config.py`, `app/security.py`, Compose |
| `LOG_LEVEL` | `info` | debug, info, warning or error | `app/config.py`, Compose |
| `WEB_CONCURRENCY` | `1` (set by Compose) | Must stay 1: the scheduler and event bus are in-process, so a second worker would ring every call twice | `docker-compose.yml`, Dockerfile |
| `NADI_DATA_DIR` | `data` | Reference data directory (internal) | `app/config.py` |
| `NADI_RUNTIME_DIR` | `data/runtime` | SQLite file and temporary uploads, the Docker volume (internal) | `app/config.py` |
| `NADI_SEED_DEMO` | `1` | Demo mode only (no Sarvam key): fills the demo patient with sample medicines, 30 days of history and open alerts on first start. `0` starts empty. | `app/config.py`, `app/demo_seed.py`, Compose |
| `NADI_OCR_ENGINE` | empty | Empty keeps the vision provider path. `auto`, `tesseract` or `rapidocr` read an uploaded photo with on-device OCR and fixed rules instead (no AI model); anything the rules cannot read is asked, never guessed. `tesseract` needs the `tesseract-ocr` package (installed in the Docker image: `tesseract-ocr`, `tesseract-ocr-eng`, `tesseract-ocr-hin`). See [docs/OCR_BENCH.md](docs/OCR_BENCH.md). | `app/config.py`, `app/rx/vision_job.py`, Compose |
| `NADI_SCHEDULER_ENABLED` | `true` | Tests turn the scheduler off (internal) | `app/config.py` |

## Check-ins

Nadi acknowledges a feeling the patient mentions on a dose call with one fixed line ("I'm sorry you're feeling tired."), in English or Hindi. It adds "I'll let your family know" only when the family's Feeling switch is on and the note is recorded. It never diagnoses, never advises treatment, and never calls anything normal or safe; urgent words (chest pain, dizziness, breathing) keep the 108 line and the urgent alert instead.

When the patient tells how they feel instead of answering, Nadi replies like a caregiver with fixed lines: sympathy, "I'll make a note of it" (only when the Feeling switch is on and it is recorded), "please tell your family or your doctor" for pain, dizziness, weakness and headache, a gentle "please take some rest", and then the same question again in softer words ("Whenever you're ready: have you taken your medicines?"). Each line has two or three variants that rotate by call, so a sentence is not repeated within a call. What is recorded follows what the call understood (taken, not yet, eaten, not eaten), so the Activity screen and the call never disagree; a "not yet" to the meal question is logged as a skipped meal but does not alert. Every spoken line of a turn is stored as its own row of the call log. After two silent replies at the meal question Nadi says it will ask about the medicines instead.

It also asks at most two short questions a day, on a dose call that is already happening (no extra calls), after the dose is recorded as taken:

- How are you feeling today? On the first dose call at or after the patient's lunch time. Needs the Feeling switch.
- Did you get your walk or exercises in today? On the last dose call of the day. Needs the Walks and water switch.
- Have you had enough water today? Also on the last call, only if fewer than two questions were asked that day and water was not asked the day before. Needs the Walks and water switch.

A question is skipped when the patient already said something on that topic today, when it was already asked today, when the dose call ended "not yet", or when calls or consent are off. Answers are logged on the Activity screen like volunteered ones. A walk or water answer never raises an alert. If no dose call falls after lunch, the feeling question is simply not asked that day.

## Emergency redirect (simulated)

When the patient says an emergency word (chest pain, breathlessness, a fall, fainting: the same words as the 108 line), Nadi no longer only says "see a doctor". It stays with her and says one calm fixed line that names the caregiver and keeps the emergency number ("I'm alerting Priya right now. Please stay where you are. If it feels serious, please call 108."), writes the urgent alert, and rings the caregiver's phone at `/caregiver-phone` with the patient's own words. When the caregiver accepts, Nadi tells the patient "I'm connecting you to Priya now" and both screens show Connected. If the caregiver declines or does not answer within 60 seconds, Nadi rings the next contact from setup step 1; if nobody answers it tells the patient "I couldn't reach your family. Please call 108 now." and writes a high-severity "Could not reach family" alert. Until someone taps "I'm with her" on the caregiver phone (or marks the urgent alert handled), Nadi calls the patient back every 5 minutes, at most 3 times, and re-rings the contacts each round. Other symptoms (a headache, tiredness) never start this.

Everything here is simulated in the browser: no real phone call is placed and no real audio is bridged, and the caregiver phone says so on screen. The family rules still apply: with "urgent words" off, or without the caregiver-view consent, Nadi says only the 108 line (as before). Quiet hours never hold an emergency back. The demo has an "Open caregiver phone" link and a "Simulate emergency (demo)" button beside the phone at `/phone`. The Hindi lines are not native-reviewed. The timings are constants in `app/emergency/model.py`, not environment variables. See [docs/ALERTS.md](docs/ALERTS.md) and [docs/VOICE_FLOWS.md](docs/VOICE_FLOWS.md).

## Measure it

- `bash scripts/test.sh` runs the whole test suite inside the image, in demo mode.
- `docker compose run --rm --no-deps nadi python scripts/eval.py` runs the evaluation with no key and no network (add `--live` with a key set to run the live half).
- `python scripts/ocr_bench.py` runs every available OCR engine over the synthetic prescription corpus in `data/eval/rx_corpus/` and reports per-field accuracy, flagged versus wrong-but-confident rows and latency; the numbers and the recommendation are in [docs/OCR_BENCH.md](docs/OCR_BENCH.md). The corpus is rebuilt by `scripts/make_rx_corpus.py`.
- `bash scripts/smoke.sh` runs the whole no-key path in an isolated Compose project, including a restart.
- `bash scripts/fresh_clone_smoke.sh` clones the committed HEAD with no `.env` and runs the judge path end to end.
- `python3 scripts/secret_scan.py` scans every commit and the tracked files for a key.

The results are in [data/eval/RESULTS.md](data/eval/RESULTS.md), regenerated by the script. The numbers are not copied here, so this file cannot go stale. Sections:

- EVAL-01 extraction accuracy before and after confirmation, per field, scored against paper truth. Source: hand-written fixtures, not Sarvam output.
- EVAL-02 intents: the deterministic parser on the committed utterance sets (author-written), and the model fallback set, scored only with a key.
- EVAL-03 the schedule tests and the matcher tests, run inside the eval.
- EVAL-04 latency p50 and p95 per stage, measured only with a key.

The utterance sets were written by the parser's author, so their scores are regression guards and not accuracy claims.

## Known limits

- Stop is cleared only by demo reset. There is no in-product resume.
- Family rules (setup step 4) and what enforces them: medicine reminders off places no dose call; quiet hours (optional, off by default; setup step 1 has a "Quiet hours" switch with From and To times) place no call only while switched on; "Nadi calls again after 15 min" off skips the one re-call (the meal call-back stays); meals off stops meal records, missed-meal alerts and meal-profile flags; walk and water and "how she feels" off stop those records; urgent words off stops the caregiver alert (Nadi still tells the patient to call 108); "ask me first" keeps an order waiting for approval while "order within budget" places a DEMO order at once. Stored only: the best times to call, the budget amount (demo orders carry no price to compare) and the pharmacy name (only the DEMO partner exists).
- Allergy, condition and diet flags come from a small demo list (`data/profile_rules.json`), not medical advice. A flag asks the family to check with the doctor or pharmacist; no flag never means a medicine or food is safe.
- A setup call answered "No", or a stop phrase on the setup call, is "Not now" per D-P6: nothing saved, "Call again" offered, no stop flag, no refusal alert.
- Uncalled doses read "Not called" and do not escalate.
- Hindi is not native-reviewed.
- The Hindi phrase and warning-word lists are not native-reviewed.
- Real-mic voice is untested: auto-listen with end-of-speech detection on dose calls and hold-to-talk elsewhere are built and checked with source tests and fakes only, never on a real device microphone. A live Saaras 400 error was seen once; its cause is now logged.
- The phone is simulated in the browser. No claim of real phone calls.
- The greeting "Namaste {name}." is browser-voiced or caption-only, not Bulbul.
- Questions on the patient screen are answered from the saved plan only: without a key by four fixed intents, with a key by sarvam-105b behind the PII scrubber with a plan-only prompt, reasoning off, 160 tokens, an 8 second timeout and a strict output check, otherwise the fixed line. Plan-scoped answers use wider wording than the four intents (for example next call, which tablet now, what is X for, my plan).
- This is the one deliberate exception to "no free-form LLM text to patients" (D-07 over CLAUDE.md). The output check is heuristic, not a proof; Hindi model answers are checked for digits, times, advice words, drugs.csv names and Latin-script words only (Devanagari words are not vocabulary-checked), and the Hindi wording is Claude-authored, not native-reviewed.
- Nothing a patient asks or hears is stored or logged, and the answer bubbles vanish on reload; the only write is the fixed warning alert.
- The live model path was tested with fakes only and needs a developer check with a real key.
- "Stop calling me" typed or spoken into the question box is not a call stop (CALL-11 is on calls); it gets the fixed line.
- The mic appears on the patient screen only after a plan is saved.
- Fixed lines may carry committed Bulbul audio, but answers themselves are browser voice only.
- The Day-1 live probes for Document AI and Saaras were skipped and are pending (docs/PROBES.md). The three sample prescriptions are hand-written fixtures and no sample photos are in the repo; the demo labels them "Hand-written fixture (not recorded output)".
- `data/drugs.csv` has 223 medicines (common generics and brands). The rows are team-entered and not clinically reviewed.
- The setup call's Yes saves the schedule and the meal times in two transactions, a recorded known limit (WR-09, D-P4, pinned by `tests/test_plan_line_truth.py`).
- PII scrubber: an identifier spoken as number words is not detected.

Open review findings, recorded and not fixed:

- WR-02 — Phase 2 mutation routes can change a chat prescription mid-call, causing a 500 or a saved plan different from the one told
- WR-05 — "I am having dinner at 8" is not read, because the word "am" is taken as an a.m. marker
- WR-06 — Boundary words are accepted as exact meal times ("before 8", "8 baje ke baad", "8 baje tak")
- WR-07 — Bedtime windows after midnight parse but can never be accepted, and the answer is a misleading message
- IN-01 (02.1) — The profile form can overwrite the meal times the setup call just saved
- IN-02 (02.1) — A missing clock block in lexicon.json silently disables spoken times
- IN-03 (02.1) — The phone shows "Answered on another screen" when the prescription moved on
- IN-04 (02.1) — chat_view documents itself as read only but expires calls and publishes events

Review infos not yet triaged:

- Phone-number masking on the dashboard is cosmetic; the API returns full numbers unauthenticated (Phase 1 IN-04)
- Hand-written fixtures carry invented per-field confidences that the cards render like model output (Phase 2 IN-02)
- TTS cache keeps audio of any OCR text that is spoken (Phase 2 IN-03)

## Security and privacy

- The demo has no authentication. The default bind is 0.0.0.0 and `ALLOWED_HOSTS` accepts any host, so do not expose a demo that holds real patient data; set `APP_BIND=127.0.0.1` and a specific `ALLOWED_HOSTS` for anything beyond a demo. The API returns full phone numbers (Phase 1 review IN-04).
- The prescription photo is deleted once the schedule is saved.
- Aadhaar, PAN, ABHA, mobile numbers and the patient and caregiver names are removed before any text reaches the LLM.
- No call audio or transcript is kept.
- `.env` is gitignored, only `.env.example` is committed, and `python3 scripts/secret_scan.py` checks the whole history.

## Repository map

- `app/` the FastAPI app: `api/` routes, `calls/` setup and dose conversations, `rx/` prescription reading and confirmation, `schedule/` the dose schedule engine, `providers/` demo and Sarvam providers, `web/` the plain HTML and JS pages.
- `data/` reference data baked into the image (`drugs.csv`, `sound_alike.csv`, phrases, intents, warning words, recorded audio, eval truth).
- `tests/` the test suite; `scripts/` smoke, eval, secret scan and probe scripts.
- [CLAIMS.md](CLAIMS.md) lists what the deck may say, with the proof for each claim, and what must not be claimed.
