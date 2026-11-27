<!-- GSD:project-start source:PROJECT.md -->

## Project

**Nadi**

Nadi is a proactive + reactive voice medicine companion for elderly Indian patients and their caregivers. A caregiver photographs the prescription; Nadi reads every medicine back aloud in the caregiver's language, takes voice corrections, and builds a dose schedule. Nadi then calls the patient at dose times in their language, listens for "taken", escalates missed doses to the caregiver, and answers questions about this prescription any time ("Ask Nadi").

One-liner: **"The prescription that talks: it calls you when it's time, and answers when you ask — in your language."**

Built for the Wispr Flow hackathon, by voice with Wispr Flow.

**Core Value:** **Photo → voice confirmation → schedule.** A caregiver photographs an Indian prescription, Nadi reads each medicine back aloud in Hindi or English, the caregiver confirms or corrects by voice, and a correct schedule comes out. If everything else is cut, this must work end to end.

### Constraints

- **Timeline**: Deadline 30 Nov 2026, 11:59 PM IST; code freeze target 30 Nov, 2 PM — 4 days from init (Fri 27 → Mon 30)
- **Run**: `docker compose up` must start the app on a fresh clone with NO API keys (demo mode) — judges will run it
- **Security**: Public repo, no secrets; `.env.example` + README list every variable; `.env` gitignored
- **Honesty**: Deck is checked against code — only claim what's built, only build what's claimed
- **Tech stack**: Python 3.11, FastAPI + plain HTML/JS on port 8000; APScheduler in-process; SQLite on a Docker volume
- **AI providers**: Sarvam Vision (OCR, behind interface; general vision LLM fallback), Saaras v4 STT (`keyterms` = patient's brand names), Bulbul TTS, Sarvam 105B LLM (strict JSON) for correction parsing + intent fallback
- **Matching**: rapidfuzz + metaphone vs `drugs.csv`; sound-alike pairs from `sound_alike.csv` always confirmed
- **PII**: Presidio (IN_AADHAAR, IN_PAN, custom IN_ABHA, IN_MOBILE) before any text goes to an external LLM; prescription photo stored only until confirmation, then deleted
- **Telephony**: Simulated in-browser phone (incoming + outgoing) is the core demo; real calls (Sarvam Samvaad / Exotel) optional behind provider interface when keys exist
- **Data**: `/data` holds `drugs.csv`, `shorthand.json`, `sound_alike.csv`, `phrases_{hi,en}.json` (ta/kn later), `warning_words.json`, `intents_*.json` — only publishable data
- **Languages**: English + Hindi are v1 (polished, tested). Tamil, then Kannada, only if time allows — never claimed in the deck unless built and tested

<!-- GSD:project-end -->

<!-- GSD:stack-start source:research/STACK.md -->

## Technology Stack

## TL;DR: What changed vs. the decided stack

| # | Finding | Impact | Confidence |
|---|---------|--------|------------|
| 1 | **"Sarvam Vision" exists but is NOT a chat/vision-LLM endpoint.** It is the Document AI product (`/doc-ai/v1/job/*`): asynchronous job (submit, poll, fetch), not request/response. `extract` takes a JSON schema and returns per-field `confidence` (0-1) plus bbox. | The `VisionProvider` interface must be async-job shaped (poll with timeout). Fits the "strict JSON + per-field confidence" requirement natively. | HIGH (docs) |
| 2 | **Presidio ships `IN_AADHAAR` and `IN_PAN` (also `IN_VOTER`, `IN_PASSPORT`, `IN_GSTIN`, `IN_VEHICLE_REGISTRATION`) but all are `enabled: false` in the default registry.** `AnalyzerEngine()` out of the box detects none of them. Must be added explicitly. `IN_ABHA` and `IN_MOBILE` need custom recognizers. | Build the registry by hand (code in section 5). Verified locally on presidio-analyzer 2.2.366. | HIGH (tested) |
| 3 | **spaCy `en_core_web_sm` is not needed** for the four required entities (all regex/checksum). Presidio has a `no_op` NLP engine. `spacy` the package is still pulled in as a Presidio dependency (about 35 MB wheel), but the model download (12.8 MB wheel, fetched from a GitHub release URL at build time) can be dropped. | Removes a build-time network dependency on GitHub and about 1-2 s of startup model load. Keep the model only if you want PERSON detection. | HIGH (tested no_op) |
| 4 | **Use `jellyfish` 1.3.0 for metaphone, not the PyPI `metaphone`/`Metaphone` packages** (last release 2016, sdist only). `doublemetaphone` 1.2 is the only real double-metaphone with cp311 wheels. | See section 6. | HIGH |
| 5 | **Chat endpoint auth is documented inconsistently** (Bearer vs `api-subscription-key`). Both are accepted per the overview page. | Send both headers. | MEDIUM |
| 6 | **Real telephony (Exotel/Sarvam Voice Agents) is NOT feasible in 4 days.** The Exotel outbound docs contain a literal TODO placeholder, setup needs Exotel account + ExoPhone + Sarvam org/workspace IDs, and TRAI NDNC blocks apply. | Keep `TelephonyProvider` interface, ship only `SimulatedBrowserPhone`. Do not claim real calls in the deck. | MEDIUM-HIGH |
| 7 | **`getUserMedia` (mic) needs a secure context.** `http://localhost:8000` works; `http://<laptop-LAN-IP>:8000` on a caregiver's phone does NOT. | Mobile-first demo needs a tunnel (cloudflared/ngrok) or demo on the laptop. | HIGH |

## Recommended Stack

### Core Framework

| Technology | Version (pin) | Purpose | Why | Confidence |
|------------|---------------|---------|-----|------------|
| Python | 3.11 (`python:3.11-slim`) | Runtime | Decided. Every dependency below ships `cp311` manylinux wheels (dry-run resolved on linux x86_64, zero source builds, so no `build-essential` needed in the image). Note numpy 2.5.x requires >=3.12; pip correctly resolves numpy 2.4.6 on 3.11. | HIGH |
| FastAPI | 0.165.0 | HTTP API + static HTML | Requires Python >=3.11. Pulls starlette 1.10.0. Serve plain HTML/JS via `StaticFiles`. | HIGH |
| Uvicorn | 0.54.0 (plain, not `[standard]`) | ASGI server | **Run exactly 1 worker** (`--workers 1`, the default). APScheduler is in-process; multiple workers = every reminder fires N times. Plain uvicorn avoids uvloop/httptools/watchfiles (not needed). | HIGH |
| Pydantic | 2.14.4 | Request/response models, **validation of every LLM/vision JSON** | Never trust model output; validate, retry once, then fall back to "ask the caregiver". | HIGH |
| pydantic-settings | 2.16.3 | Config from env | Treat empty string as "not set" (see Compose gotcha, section 9). Key presence decides demo vs live per provider. | HIGH |
| httpx | 0.29.0 | **All Sarvam calls** (STT, TTS, chat, Document AI) | See "Why raw httpx, not the `sarvamai` SDK" below. | HIGH |
| python-multipart | 0.0.34 | FastAPI file upload (prescription photo, audio blobs) | Required for `UploadFile`/`Form`. | HIGH |
| APScheduler | **3.11.3** (stay on 3.x) | In-process dose/re-call/escalation jobs | 3.11.3 is the latest stable on PyPI; 4.x is not a stable line. Use `AsyncIOScheduler`, `MemoryJobStore`, tz `Asia/Kolkata`. **Rebuild jobs from SQLite at startup** instead of persisting a job store (one source of truth, idempotent, trivial to "time travel"). Set `coalesce=True`, `misfire_grace_time=300`. | HIGH |
| tzdata | 2026.6 | IANA zones in slim image | Do not rely on the OS having `/usr/share/zoneinfo`. | HIGH |
| SQLite | stdlib `sqlite3` | patients/schedules/adherence | Decided. Use WAL mode (`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000`). One connection per request/job (cheap). No SQLAlchemy: extra layer for a vibe-coder with 4 days and about 6 tables. | MEDIUM (opinion) |

### AI Providers (all verified against docs.sarvam.ai, 27 Nov 2026)

| Capability | Endpoint | Model / version | Confidence |
|------------|----------|-----------------|------------|
| Prescription extraction | `POST /doc-ai/v1/job/extract` (+ `GET .../{job_id}/status`, `GET .../{job_id}/results`) | Sarvam Vision (3B state-space VLM, served as Document AI) | HIGH on contract; **SPIKE** on single-image upload and array-confidence shape |
| STT | `POST /speech-to-text` (multipart) | `saaras:v4` | HIGH |
| TTS | `POST /text-to-speech` (JSON) | `bulbul:v3` (default) or `bulbul:v4-flash` | HIGH |
| LLM (strict JSON) | `POST /v1/chat/completions` | `sarvam-105b` | HIGH on contract; MEDIUM on JSON-schema reliability |

#### Language codes (all verified)

#### Sarvam Vision / Document AI (`extract`)

- **Flow:** `POST /doc-ai/v1/job/extract` (multipart: `file`, `schema` as a JSON *string*, `language`, `output_format=json`, `mode=basic|advanced`) returns `{job_id, status:"pending"}`. Poll `GET /doc-ai/v1/job/{id}/status` every 2-3 s until `completed | partially_completed | failed | rejected`. Then `GET /doc-ai/v1/job/{id}/results`.
- **Schema:** exactly one of `schema` (JSON Schema object serialised with `json.dumps`; root `type: object`; types string/number/integer/boolean/object/array; optional `enum` and `description`; max nesting depth 4) or `config_id`. Sending both or neither is a 400. **Put an `enum` on `food` (`AC|PC|none`) and on `pattern` where possible; write specific `description`s ("brand name exactly as printed, do not expand to generic").**
- **Response:** `result` (your fields), `annotations` (mirrors `result`; each field has `confidence` 0-1 and `sources` with `page_num`, `bbox_norm`). Field not found returns `null`, confidence `0`. This is the per-field confidence the brief asks for, no LLM self-rating needed.
- **Formats/limits:** PDF, PNG, JPEG, TIFF, DOCX, ZIP (flat JPG/PNG). 100 MiB per file. Extract: 500 pages/request. Parse: 20 pages/request. GIF rejected. Rate limit 300 req/min for submit/upload, 6000/min for status/results (org-wide, shared across Parse/Extract/Split/Classify). **Older Sarvam pages still say 10 pages and 10 req/min.** Docs conflict; implement 429 backoff and do not assume headroom.
- **Not verified, SPIKE on Day 1 of the setup phase (about 30 min with the real key):**
- **Secondary path (in-house):** `POST /doc-ai/v1/job/parse` (`output_format=md`) to OCR text, then Presidio scrub, then `sarvam-105b` json_schema to structure. Per-field confidence would be LLM-guessed, so mark these as lower confidence. This is the path where Presidio is genuinely load-bearing.
- **General vision LLM fallback (behind `VisionProvider`):** Make it config-driven (`VISION_FALLBACK_PROVIDER`, `VISION_FALLBACK_MODEL`, its own key). No source found ranks any vendor on Indian handwritten prescriptions, so do not pin a model ID in research; pick whichever vision-capable model the team already has a key for, force a JSON schema, and **require the model to output a 0-1 confidence per field and `null` instead of guessing.** Confidence: LOW on which model, HIGH on the interface shape.

#### STT: Saaras v4 (`POST /speech-to-text`, multipart/form-data)

| Field | Value for Nadi |
|-------|----------------|
| `file` | Browser blob. WAV, MP3, AAC, AIFF, OGG, OPUS, FLAC, MP4/M4A, AMR, WMA, **WebM** and PCM are accepted; codecs mostly auto-detected. |
| `model` | `saaras:v4` (default; v3 is legacy; **`keyterms` only works on v4**) |
| `mode` | **`codemix`** for medicine confirmation and corrections (native script for Tamil/Hindi words, English/brand words stay in Latin script so they match `drugs.csv`). `transcribe` would render brand names in Tamil/Devanagari script. `verbatim` keeps fillers. Verify on a real utterance. |
| `language_code` | `ta-IN` / `hi-IN` / `en-IN` (patient/caregiver profile language). Omit or `unknown` for auto-detect, but pass explicitly when known (short utterances). |
| `keyterms` | JSON-encoded array in ONE form field: `json.dumps(["Dolo 650","Combiflam"])`. Max **50 terms, 64 chars each**. One phrase per list item (not comma-joined). It biases, it does not guarantee. Do not use `keyterm` or `hotwords`. Send the patient's matched brand names (Latin script). |
| Limits | REST is intended for **<30 s** per request (cap client recording at about 15 s). 16 kHz best; multichannel is mixed to mono; PCM only 16 kHz and requires `input_audio_codec`. Max file size not stated. |
| Response | `{request_id, transcript, language_code, language_probability?}` |
| Errors | 400/403/429/500/503 with `{error:{request_id,message,code}}` |

#### TTS: Bulbul (`POST /text-to-speech`, JSON)

- Body: `{text (1-2500 chars), language_code, speaker, model, pace 0.5-2.0, speech_sample_rate, output_audio_codec, enable_preprocessing, ...}`. Response `{request_id, audios:[base64,...]}`; **decode every item and concatenate/queue**.
- `model`: `bulbul:v3` (default; 37 speakers: shubh, priya, kavitha, ritu, ...) or `bulbul:v4-flash` (200+ personas named `<name>_<lang>_<style>`). Speaker names are **case-sensitive and per-model** (mismatch gives a 400 that lists the valid ones). Docs do not map v3 speakers to languages: **SPIKE: audition 2-3 speakers per language and write the chosen `speaker` per language into config.** Use a calm, slightly slower `pace` (about 0.9) for elderly listeners.
- `enable_preprocessing: true` for text mixing numbers and Latin brand names into Tamil/Hindi sentences (verify audibly, since brand-name pronunciation in Tamil is the main audible risk). `dict_id` (`p_xxxxxxxx`) is a pronunciation dictionary option if a brand is mangled; skip unless needed.
- Codecs: `wav` (default, 22.05 kHz), `mp3`, `opus` (needs `speech_sample_rate` in 8/16/24/48 kHz; the 22.05 kHz default returns 400), `mulaw`/`alaw` at 8 kHz for real telephony later. **Use `mp3` for browser playback and for committed demo audio** (smaller; plays everywhere).
- **Always cache TTS on disk** keyed by `sha256(model|speaker|lang|pace|text)`. Dose-call scripts are templated and repeat, which gives lower latency, lower cost, and the demo survives a flaky network.

#### LLM: `sarvam-105b` (`POST /v1/chat/completions`)

- Models on V1: `sarvam-105b` (128K ctx; reasoning on by default) and `sarvam-105b-conversations` (32K ctx; always non-reasoning; tuned for voice agents). V2 is beta; stay on V1.
- **Auth:** docs conflict (Authentication block lists both; samples use Bearer or `api-subscription-key`; overview says both work). Send **both** `api-subscription-key: <key>` and `Authorization: Bearer <key>`.
- **For strict-JSON jobs (correction parsing, intent fallback):** `model: "sarvam-105b"`, `reasoning_effort: null` (turns thinking off: lower latency and cost; reasoning tokens otherwise eat `max_tokens` and can leave `content` empty), `temperature: 0.1`, `max_tokens: 512+` (default 2048), and
- Closed intent list goes in the schema as an `enum`; the schema constrains shape, not your business rules (e.g. verify a parsed "500, not 650" refers to a medicine that exists on the Rx).
- Pricing (introductory through end of 2026): Rs 10 per 1M input tokens, Rs 25 per 1M output tokens. Negligible at demo scale.
- Rate limits for STT/TTS/chat are only on the pricing page (not retrievable). Treat as unknown (LOW); implement 429 retry with backoff.
- Open question for the roadmap: `sarvam-105b-conversations` may have lower latency for in-call classification, but JSON-schema support on it is unconfirmed. Default to `sarvam-105b` + reasoning off; A/B on the 30-utterance eval if latency is poor.

### Matching, PII, and text libraries

| Library | Version (pin) | Purpose | Why / notes | Confidence |
|---------|---------------|---------|-------------|------------|
| rapidfuzz | 3.14.6 | Fuzzy brand matching | Requires Python >=3.11, cp311 wheel. Use `process.extractOne` with `fuzz.WRatio` plus a score cutoff; normalise with `utils.default_process`. | HIGH |
| jellyfish | 1.3.0 | `metaphone()`, `soundex()`, `nysiis()`, `jaro_winkler_similarity` | Maintained (release 2026-10-16), cp311 manylinux wheels, pure function API. Use `jellyfish.metaphone`. | HIGH |
| doublemetaphone | 1.2 (optional) | Primary + alternate codes | Only real double-metaphone with cp311 manylinux wheels (2025-05). Add only if single metaphone shows too many misses on the sound-alike eval. | MEDIUM |
| presidio-analyzer | 2.2.366 | PII scrub before any external LLM call | Python >=3.11, <3.15. Core deps: spacy, phonenumbers, regex, tldextract, pydantic, pyyaml, numpy. | HIGH |
| spacy | 3.8.18 | Presidio dependency (installed regardless) | Not used for inference if `no_op` NLP engine is chosen. | HIGH |
| en_core_web_sm | 3.8.0 (**optional**, 12.8 MB wheel) | Only if PERSON/LOCATION NER wanted | Hosted on GitHub releases (build-time network dependency). English-only: will not catch Tamil/Hindi names in native script anyway. | HIGH |
| Pillow | 13.0.0 | Resize phone photos to about 2000 px long edge JPEG q85; `ImageOps.exif_transpose` | Phone photos are 12 MP with EXIF rotation; shrinking cuts upload and latency, and exif transpose avoids sideways-image OCR failures. Needs Python >=3.11. | HIGH |
| pytest | 9.2.0 (dev) | Schedule-engine unit tests, intent eval | Highest-harm failure is dose timing; test every pattern mapping and AC/PC/HS/SOS edge. | HIGH |
| pytest-asyncio | 1.5.0 (dev) | Async route/provider tests | Only if testing async code paths; FastAPI `TestClient` (sync) covers most. | HIGH |

## Installation

# optional (only if PERSON NER wanted):

# https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl

# optional: doublemetaphone==1.2

## Presidio specifics (verified locally on 2.2.366)

- `RecognizerRegistry().load_predefined_recognizers()` yields **no** IN_* entities. `default_recognizers.yaml` lists `InPanRecognizer`, `InAadhaarRecognizer`, `InVehicleRegistrationRecognizer`, `InPassportRecognizer`, `InVoterRecognizer`, `InGstinRecognizer` with `enabled: false`. Enable by adding the classes to the registry (below).
- `InAadhaarRecognizer`: pattern plus Verhoeff-style checksum, score 1.0 on a valid number. Checksum-invalid 12-digit numbers will not be flagged (acceptable).
- `InPanRecognizer`: base score only **0.1** (context-boosted higher) and a false positive on `-1234-5678` fragments at 0.01. Use `score_threshold=0.05` and add a stricter custom `[A-Z]{5}[0-9]{4}[A-Z]` pattern at 0.6 if needed.
- `PhoneRecognizer(supported_regions=["IN"], supported_entity="IN_MOBILE")` matched `+91 98765 43210` at 0.4 (use `score_threshold=0.3`). Add a custom `\b[6-9]\d{9}\b` pattern for bare 10-digit mobiles.
- `IN_ABHA` needs a custom `PatternRecognizer`: 14-digit `NN-NNNN-NNNN-NNNN` at 0.85 and address `name@abdm` / `name@sbx` at 0.8, with context words `abha`, `health id`, `ayushman`.
- Analysis of a realistic string took about 6 ms with the `no_op` engine.

# analyzer.analyze(text=..., language="en", score_threshold=0.05)

## Phonetic matching specifics (verified locally)

- Short brands produce very short codes (`Dolo` is `TL`), so phonetic equality alone has high collision risk (Dolo/Dulo/Tulo). **Use phonetics as a candidate generator and rapidfuzz as the ranker**, require both an absolute score cutoff and a margin over the runner-up, and route anything in `sound_alike.csv` to mandatory confirmation.
- Brand-vs-generic spoken forms (`Amlong` vs `Amlodipine`, codes AMLNK vs AMLTPN) are not bridged by phonetics. That is a data job: put common generic names and aliases in `drugs.csv`.
- Normalise before matching: lowercase, strip strength tokens (`650`, `mg`, `tab`, `T.`, `Tab.`), collapse whitespace; match on brand only.

## Browser audio and speech (verified via MDN/WebKit sources; confirm on devices)

| Concern | Finding | Recommendation | Confidence |
|---------|---------|----------------|------------|
| MediaRecorder format | Chrome/Edge: `audio/webm;codecs=opus`. Firefox: `audio/ogg;codecs=opus` (or webm). Safari/iOS **before 18.4**: `audio/mp4` (AAC) only; Safari 18.4+ (Mar 2025) also supports webm/opus. All of webm, ogg, opus, mp4/m4a are on Saaras' accepted list. | Feature-detect: try `audio/webm;codecs=opus`, then `audio/ogg;codecs=opus`, then `audio/mp4`; use the **same extension in the upload filename** (`rec.webm`/`.ogg`/`.m4a`) so the server auto-detects. Send as-is, **no ffmpeg in the container**. | MEDIUM (format support documented; end-to-end acceptance is SPIKE) |
| SPIKE | Chrome's MediaRecorder WebM has no duration header, and WebKit has had WebM orientation/decoding bugs. | 15-min test: record on Chrome desktop, Android Chrome, and iPhone Safari and POST to `/speech-to-text`. **Fallback (about 40 lines of JS):** encode 16 kHz mono PCM WAV in the browser via `AudioContext`/`OfflineAudioContext`; format-proof and Saaras' preferred rate. | n/a |
| Recording length | REST STT intended for <30 s | Hard-stop at 15 s with a visible timer; push-to-talk (hold or tap-toggle) with large buttons for elderly/caregiver use. | HIGH |
| Secure context | `getUserMedia` needs HTTPS or `localhost` | Judges on `localhost:8000` are fine. Phone-on-LAN demo needs a tunnel. Add a typed-input fallback always (already required). | HIGH |
| `speechSynthesis` voices | Voices load async (wait for `voiceschanged`). Chrome desktop's Google voices are online-only and the list is limited; presence of `ta-IN`/`hi-IN` could not be confirmed from sources. Windows Tamil voice (Valluvar) requires manual install. macOS voice names unverified. | Never hardcode voice names. Filter `v.lang.toLowerCase().startsWith('ta'|'hi')`; if none, **fall back to pre-generated Bulbul mp3** and show the text on screen. Treat `speechSynthesis` as last resort only. | MEDIUM |
| **Demo-mode audio plan** | Judges run without keys, so Bulbul is unavailable. | Commit pre-generated mp3s (via a one-off `scripts/pregen_audio.py` run by the dev with a key) for the 3 sample Rxs' read-backs, the welcome and dose-call templates, and fixed replies in ta/hi/en. Safer than `speechSynthesis` for Tamil. Only publishable, self-made content. | HIGH |

## Telephony feasibility (4-day hackathon)

- Sarvam outbound goes via Voice Agents/"Samvaad": `POST https://apps.sarvam.ai/api/outbounds/v1/orgs/{org_id}/workspaces/{workspace_id}/outbounds` (Instant Outbound API) with a webhook for results, or Campaigns in the dashboard.
- Prerequisites: Exotel account (Account SID, API Key, API Token shown once, regional base URL `api.in.exotel.com`), an ExoPhone, an Exotel App routing to the Sarvam agent, a Sarvam Voice Agents org/workspace. The published Exotel outbound page still has `TODO: Add Exotel-specific outbound setup steps here once confirmed`, and Sarvam's docs are inconsistent on whether credentials are needed.
- Calling real numbers is subject to TRAI NDNC checks (the webhook returns `"Phone number is registered under TRAI NDNC"` failures); Indian telephony onboarding/KYC lead time is days, not hours.
- Also Samvaad would run its **own** STT/LLM/TTS loop and conversation state, bypassing the deterministic intent engine and the "no free-form LLM answers" safety rule. It conflicts with the design rather than just adding scope.
- **Do:** keep a `TelephonyProvider` interface (`place_call(patient, script)`) with only `SimulatedBrowserPhone` implemented (incoming-call UI, audio playback, mic reply). Pre-shape TTS output (`mulaw`/8 kHz option) only if time remains. Do not mention real calls in the deck except as roadmap. This is already first in PROJECT.md's cut order.

## Docker / Compose (verified against Docker docs; local Docker Desktop has Compose v2.35.1)

- `env_file` long syntax is `- path: .env` with `required: false`; **`required` defaults to true**, and when false a missing file is silently ignored. (HIGH, official container-spec docs.)
- Because `.env` may be absent, also surface optional vars via `environment:` with empty defaults (`SARVAM_API_KEY: ${SARVAM_API_KEY:-}`) so the variable list is explicit. **The app must treat empty string as "no key" and fall back to demo mode** (a common bug: `""` is truthy-looking in config but not a valid key).
- Port: `ports: ["${APP_PORT:-8000}:8000"]`. Container always listens on 8000.
- `develop.watch` works only for services with `build:` (not `image:`); needs `stat`/`mkdir`/`rmdir` in the image (present in slim) and a container `USER` that can write the target. Suggested rules: `sync` on `./app` and `./static` to `/code/...`; `rebuild` on `requirements.txt`. Globs are unsupported; `.git` is auto-ignored. Run with `docker compose up --watch`.
- Healthcheck: `/health` must be a cheap route not touching Sarvam. `python:3.11-slim` has **no curl**; use `python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"` in `healthcheck.test`, or install nothing and use that.
- Volume: `nadi-data:/code/data/runtime`. SQLite file and the (temporary) uploaded photo live there; delete the photo immediately after confirmation (design rule). Do not put `drugs.csv` etc. in the volume (bake `/data` into the image so a stale volume never shadows updated data).
- Scheduler + `develop.watch` restarts: on restart, **rebuild jobs from SQLite**; don't assume in-memory jobs survive.

## Alternatives Considered

| Category | Recommended | Alternative | Why Not (or when) |
|----------|-------------|-------------|-------------------|
| Sarvam client | raw httpx | `sarvamai` 0.1.50 SDK | Fine if the dev wants copy-paste samples; adds `websockets` and version churn. SDK `connect()` lacks `keyterms`. |
| Vision/OCR | Sarvam Document AI `extract` (primary) | Parse + 105B structuring | Lower confidence quality (LLM-guessed). Use as secondary. |
| Vision/OCR | Sarvam | General vision LLM | Required fallback behind the interface; pick by available key. |
| Metaphone | jellyfish | `doublemetaphone` | Add if single-code recall is insufficient. |
| Metaphone | jellyfish | PyPI `metaphone` / `Metaphone` 0.6 | Stale since 2016, sdist-only. |
| PII NLP | Presidio `no_op` engine | spaCy `en_core_web_sm` | Only if PERSON NER wanted; the four required entities are regex/checksum. |
| Scheduler | APScheduler 3.11.3 | Celery/RQ/cron | Decided: single container, no Redis. |
| STT | REST `/speech-to-text` | Streaming WebSocket (`/speech-to-text-realtime/ws`) | Short utterances (<15 s) make REST adequate; streaming adds browser/WS complexity. Streaming keyterms docs are inconsistent. |
| DB | stdlib sqlite3 | SQLAlchemy 2.1.9 | Extra abstraction for about 6 tables. |

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| Alpine base image | spaCy/numpy/blis musl wheel gaps | `python:3.11-slim` (decided) |
| `uvicorn --workers N` | Duplicate scheduler jobs | 1 worker |
| APScheduler 4.x / persistent SQLAlchemyJobStore | Alpha line / second source of truth | 3.11.3 + MemoryJobStore, rebuild from DB |
| `keyterm` / `hotwords` STT fields | Explicitly deprecated | `keyterms` (JSON array string, `saaras:v4`) |
| `output_format="markdown"` on Document AI | Returns 400 | `"md"` |
| `language_code` on Document AI | Silently ignored | `language` |
| Passing `schema` as a dict to Document AI | Raises/400 | `json.dumps(schema)` |
| Hardcoded `speechSynthesis` voice names | Break per-OS | Filter by `lang`, else Bulbul mp3 |
| ffmpeg/pydub in the image | +100 MB, unnecessary: Saaras accepts webm/ogg/mp4 | Send blobs as-is; client-side WAV if needed |
| Free-form LLM output to patients | Safety (PROJECT.md) | Fixed intents + templated phrases |
| Sending `.env`, patient name or phone, or raw OCR text to any LLM | PII | Presidio-scrubbed minimal text only |

## Stack Patterns by Variant

## Version Compatibility

| Package | Compatible With | Notes |
|---------|-----------------|-------|
| fastapi 0.165.0 | starlette 1.10.0, pydantic >=2.9 | Python >=3.11 (matches our floor) |
| presidio-analyzer 2.2.366 | spacy 3.8.18 (`!=3.7.0`, `<4`), numpy <2.5, pydantic >=2.12.5, python <3.15 | All satisfied |
| numpy | 2.4.6 on py3.11 | 2.5.x needs py3.12+; let pip resolve, do not pin 2.5 |
| en_core_web_sm 3.8.0 | spacy >=3.8,<3.9 | Optional |
| rapidfuzz 3.14.6, pillow 13.0.0, pydantic-settings 2.16.3, python-multipart 0.0.34 | python >=3.11 | OK on 3.11 |
| sarvamai 0.1.50 (optional) | httpx, pydantic, websockets | Needed >=0.1.50 for `doc_ai`/`output_format` |

## Risk Register (ranked)

| # | Risk | Severity | Mitigation / phase flag |
|---|------|----------|-------------------------|
| 1 | Sarvam Vision accuracy on handwriting is unproven; async job latency | High | Day-1 spike on 3 sample images; spinner and timeout; fallback provider; voice confirmation is the safety net; report before/after accuracy honestly in the eval. |
| 2 | Extract single-image upload and array-field confidence shape unverified | Medium | 30-min spike with the real key before building the vision adapter (do NOT read `.env` into the conversation; run via env var in a scratch script). |
| 3 | Browser audio to Saaras acceptance (esp. iOS Safari) unverified end to end | Medium | 15-min device matrix spike; client-side WAV fallback ready. |
| 4 | Bulbul speaker-to-language mapping undocumented; Tamil brand pronunciation | Medium | Audition speakers; commit chosen config; pre-generate demo audio. |
| 5 | Demo reliability without keys (judges) | High | Fake providers + committed mp3 + typed fallbacks; test `docker compose up` from a fresh clone with no `.env`. |
| 6 | Doc conflicts on Sarvam limits/auth (10 rpm vs 300 rpm; Bearer vs header) | Low-Med | Send both auth headers; 429 backoff; do not state rate numbers in the deck. |
| 7 | Phone-on-LAN mic blocked (insecure context) | Medium | Tunnel or laptop demo; document in README. |
| 8 | Image size estimate unmeasured | Low | Measure at first build; the slimmest levers are dropping `en_core_web_sm` and plain uvicorn (already applied). |
| 9 | Duplicate or lost reminders on restart or multiple workers | High | 1 worker; rebuild jobs from DB; `coalesce` + `misfire_grace_time`; schedule engine unit tests; virtual clock for time-travel. |

## Sources

- https://docs.sarvam.ai/api-reference/speech-to-text/transcribe (HIGH): endpoint, params, formats, limits, response shape, language codes
- https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/keyterms.md (HIGH): keyterms limits and modes
- https://docs.sarvam.ai/api-reference/text-to-speech/convert (HIGH): TTS params, models, speakers, codecs, 2500-char limit
- https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/how-to/parse.md and .../extract.md (HIGH): doc-ai endpoints, schema rules, annotations and confidence
- https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/languages-formats-limits.md (MEDIUM): formats and rate limits (conflicts with older 10 rpm pages)
- https://docs.sarvam.ai/api/getting-started/models/sarvam-vision.md (MEDIUM): model is job-based Document AI
- https://docs.sarvam.ai/api-reference/chat/chat-completions-v1.md, https://docs.sarvam.ai/api/api-guides-tutorials/chat-completion/overview.md, https://docs.sarvam.ai/api/getting-started/models/sarvam-105b (MEDIUM-HIGH): chat contract, json_schema, reasoning_effort, pricing
- https://docs.sarvam.ai/voice-agents/deploy/telephony/exotel and https://docs.sarvam.ai/api-reference/instant-outbound/create.md (MEDIUM): telephony setup (incomplete docs)
- https://presidio.dataprivacystack.org/supported_entities/ (HIGH) plus local test of presidio-analyzer 2.2.366 (HIGH): India recognizers disabled by default; no_op engine works
- PyPI JSON API, 2026-11-27 (HIGH): all pinned versions and `requires_python`; wheel availability for jellyfish/doublemetaphone/spaCy stack; `pip install --dry-run --python-version 3.11 --platform manylinux2014_x86_64` resolution
- https://docs.docker.com/reference/compose-file/container-spec/ (`env_file` `required`) and https://docs.docker.com/compose/how-tos/file-watch/ (HIGH)
- MDN / WebKit bug threads on MediaRecorder `isTypeSupported` and Safari 18.4 WebM (MEDIUM): verify on physical devices
- MIRAGE paper (arXiv 2410.09729) (MEDIUM): context on handwritten Indian prescription OCR accuracy

<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->

## Conventions

Conventions not yet established. Will populate as patterns emerge during development.
<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->

## Architecture

Architecture not yet mapped. Follow existing patterns found in the codebase.
<!-- GSD:architecture-end -->

<!-- GSD:skills-start source:skills/ -->

## Project Skills

No project skills found. Add skills to any of: `.claude/skills/`, `.agents/skills/`, `.cursor/skills/`, `.github/skills/`, or `.codex/skills/` with a `SKILL.md` index file.
<!-- GSD:skills-end -->

<!-- GSD:workflow-start source:GSD defaults -->

## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:
- `/gsd-fast` for a trivial task inline, with no subagents and no PLAN.md
- `/gsd-quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd-debug` for investigation and bug fixing
- `/gsd-execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->

## Developer Profile

> Profile not yet configured. Run `/gsd-profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
