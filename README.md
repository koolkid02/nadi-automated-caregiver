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

1. Open http://localhost:8000/. With no profile saved the screen says "Nadi is not set up yet. Please ask your family to register you first." and shows a link, "Family: open setup".
2. Follow that link (or open http://localhost:8000/setup). Fill in the patient name, patient phone, language, caregiver name and caregiver phone, tick both consent boxes (calls, and the caregiver view), and press "Save profile". The meal times already have defaults.
3. Open http://localhost:8000/ again. This is the patient's chat (`/app` is the same page). The caregiver pages are `/caregiver`, `/setup` and `/dashboard`.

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

What you will and will not hear without a key: fixed lines (the setup call and dose call scripts, readbacks) play committed Bulbul recordings. Anything else is spoken by your browser's own voice, or shown as a caption only when the browser has no voice for the language. The greeting is browser-voiced or caption-only. Without a key dose calls use taps; the microphone says "Voice isn't available in demo mode — please type or tap." With a key, dose calls listen by themselves after Nadi speaks and end on a short silence.

## Demo versus live

| Capability | Demo (no key) | Live (key set) |
|------------|---------------|----------------|
| Vision | Sample prescriptions: recorded output where it exists, otherwise hand-written fixtures (not recorded output) | Sarvam Document AI (the photo itself is sent as it is, not scrubbed) |
| Speech-to-text | Tap replies; voice is not transcribed | Sarvam Saaras v4 |
| Text-to-speech | Pre-recorded Bulbul audio, else browser voice | Sarvam Bulbul (cached) |
| LLM | Off: fixed phrases only | Sarvam-105B (correction fallback and plan questions; personal details removed from the text it receives) |

## Environment variables

All eleven are in `.env.example`. Empty means "not set".

| Variable | Default | Meaning | Read by |
|----------|---------|---------|---------|
| `SARVAM_API_KEY` | empty | Switches the four capabilities from demo to live. Never logged or returned. | `app/config.py`, Compose |
| `APP_PORT` | `8000` | Host port the app is published on (the container listens on 8000) | `docker-compose.yml` |
| `APP_BIND` | `0.0.0.0` | Host address the port is bound to | `docker-compose.yml` |
| `NADI_ENABLE_PROBE` | `false` | `true` enables the `/probe` developer page | `app/config.py`, Compose |
| `NADI_DEBUG_VOICE` | empty | Temporary, local only: `1` adds the first 40 characters of a spoken answer's transcript to the voice routes' log line (otherwise only its length, language and script) | `app/stt_answer.py`, Compose |
| `ALLOWED_HOSTS` | `*` (any) | Extra Host names, comma-separated, for a tunnel such as `*.trycloudflare.com` | `app/config.py`, `app/security.py`, Compose |
| `LOG_LEVEL` | `info` | debug, info, warning or error | `app/config.py`, Compose |
| `WEB_CONCURRENCY` | `1` (set by Compose) | Must stay 1: the scheduler and event bus are in-process, so a second worker would ring every call twice | `docker-compose.yml`, Dockerfile |
| `NADI_DATA_DIR` | `data` | Reference data directory (internal) | `app/config.py` |
| `NADI_RUNTIME_DIR` | `data/runtime` | SQLite file and temporary uploads, the Docker volume (internal) | `app/config.py` |
| `NADI_SCHEDULER_ENABLED` | `true` | Tests turn the scheduler off (internal) | `app/config.py` |

## Measure it

- `bash scripts/test.sh` runs the whole test suite inside the image, in demo mode.
- `docker compose run --rm --no-deps nadi python scripts/eval.py` runs the evaluation with no key and no network (add `--live` with a key set to run the live half).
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
