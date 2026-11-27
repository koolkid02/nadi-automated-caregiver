# Feature Research

**Domain:** Voice-first medication adherence companion for elderly Indian patients and their caregivers (proactive reminder calls + reactive prescription Q&A + caregiver loop)
**Researched:** 2026-11-27
**Confidence:** MEDIUM overall. Competitor feature sets come from vendor marketing, press, and app-store text (little independent verification). Elderly voice-UX guidance comes from small academic studies. Tamil/Hindi phrasing is from general knowledge and must be checked by a native speaker. The 99DOTS evidence is peer-reviewed (HIGH).

---

## Competitive Landscape (what the category actually ships)

| Product | Type | What it has (verified from sources) | What it lacks / weakness |
|---------|------|--------------------------------------|--------------------------|
| **Callie Care** | US AI phone companion | Proactive daily calls over plain phone/SMS, no app or hardware; medication reminders; appointment scheduling; caregiver "easier way to monitor" | Caregiver view details not public; no prescription ingestion; company-reported traction only |
| **Joy Calls** | US AI phone companion | Daily check-in calls, no app/wifi needed; reminders (medication schedules); multilingual; calls can ring the family member | Caregiver features unspecified; medication logic is generic, not prescription-grounded |
| **ElderVoice** | US AI phone companion | Recurring check-ins, medication reminders, safety monitoring; **caregiver summaries by text/email** (medication use, mood, pain, missed dose); **immediate alert** on confusion/distress/fall; tiered plan incl. "anytime" plan where senior can call the companion | Not Indian languages; no prescription understanding |
| **Naver CLOVA CareCall** | Korean government-scale check-in | Scripted + LLM conversation about meals/sleep/health; memory of prior calls; weather-emergency dialogue; escalates to *human* welfare officers; states it is an AI "when necessary" | Not medication-specific; detection claims rest on anecdotes, no published accuracy |
| **Edesy** | Indian voice-AI platform (B2B hospitals) | Scheduled calls confirming dose taken, adherence tracking, flags concerns, side-effect escalation, appointment reminders; Hindi/English (Tamil only in a testimonial); ABDM/TRAI-compliance claims; vendor-claimed 35-45% adherence lift | Hospital buys it, not the family; prescription data comes from hospital systems, not a photo; no caregiver-facing product |
| **Iksha Labs** | Indian voice-AI (B2B) | Hindi voice agents for hospitals/diagnostics in NCR/J&K/Punjab; Kannada/Marathi/Telugu planned | No evidence of medication reminders or Tamil |
| **Khyaal / Emoha** | Indian agetech, human-staffed | Dedicated human caregiver who phones the elder; medication reminders, check-up reminders, teleconsult, ordering medicines/groceries, 24/7 emergency support | Human labour = does not scale; reminders are one service among many |
| **99DOTS** | Indian TB adherence (missed-call) | Patient *calls in* (missed call) after each dose; SMS/automated reminders; missed dose triggers SMS to provider who phones the patient | **Engagement drops over treatment; in a 597-patient urine-isoniazid validation, 99DOTS data was only suboptimally accurate** (PMC7428900/mhealth JMIR 2020) |
| **Medisafe** | Global app | Pillbox with schedule reminders, **Medfriend** caregiver notified when a dose is missed (both need the app), drug-drug interaction alerts, free + premium | Needs a smartphone/app on both ends; no voice, no Indian prescription notation, English-first |

**Takeaways that drive Nadi's scope:**
1. Every serious product has: scheduled reminder, a way for the user to confirm, missed-dose notice to a second person, and some history view. These are table stakes.
2. The "senior needs no app" pattern (plain phone call) is now the expected shape of the category (Callie Care, Joy Calls, ElderVoice). Nadi matches it; it is not a differentiator on its own.
3. Nobody in the set starts from the *prescription itself* and nobody speaks Indian prescription notation. That is where Nadi differentiates.
4. 99DOTS shows self-report adherence over-states reality and engagement decays. The dashboard must say "confirmed by patient on call", not "taken".
5. Caregiver burden is about uncertainty (an arXiv caregiver study: 72% named medication tracking the most stressful part; real-time confirmation reduces worry). Alerts must be trustworthy rather than numerous.

---

## Feature Landscape

### Table Stakes (Users Expect These)

Missing any of these = product feels incomplete or unsafe.

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Scheduled outbound reminder call at dose time | Core of the category (all phone-companion products) | MEDIUM | In demo: simulated in-browser phone. Real telephony is behind a provider interface and is first on the cut list. |
| Taken / not-yet confirmation by voice, recorded | Without confirmation it is just an alarm; Edesy/99DOTS/ElderVoice all record it | MEDIUM | Deterministic phrase match per language first. **Silence or unclear reply must never be recorded as taken.** |
| One re-call after "not yet" / no answer | Standard retry pattern; PROJECT.md specifies 15 min | LOW | Single retry only; avoid nagging loops. |
| Missed-dose notification to caregiver | Medisafe Medfriend, ElderVoice alerts, 99DOTS provider SMS | LOW-MEDIUM | PROJECT.md: two consecutive missed confirmations. Dedupe: one alert per incident. |
| Group medicines due together into one call | ~3 medicines per OPD Rx = 6-9 doses/day; one call per medicine is unusable | LOW | Part of the schedule engine. |
| Correct, deterministic schedule from prescription pattern | A wrong time is the highest-harm failure (PROJECT.md decision) | MEDIUM | 1-0-1, OD/BD/TDS/QID/HS, AC/PC, SOS, end dates; unit-tested. |
| Language support in patient's language (ta/hi/en) | 75.2% could not read English; every Indian vendor sells on language | MEDIUM | Cost is in the phrase files plus native-speaker review, not code. |
| Caregiver-visible adherence view (confirmed / due, upcoming, alerts) | Dashboard or summary is in every caregiver offering | MEDIUM | Today + upcoming doses + alert list is enough. Label as "confirmed by patient". |
| Consent capture (patient agrees to calls, caregiver sees adherence) | Privacy/trust; calls to elders without consent are a regulatory and ethical problem | LOW | Checkbox is in the brief. |
| Identify as automated assistant | Naver does this explicitly; trust and regulatory norm | LOW | A fixed phrase at the start of the welcome call; no voice imitation. |
| "Repeat" handling in calls | Older users struggle with retention and confirmation; repetition is the most-cited need | LOW | Intent in every call; replay last prompt slower. |
| Safe deferral on anything medical | Unite.ai-style guidance and PROJECT.md: no dosing/side-effect advice | LOW | Fixed "Please ask your doctor or pharmacist." |
| Warning-symptom escalation | Clinical-safety expectation; ElderVoice and Edesy both escalate concerning responses | LOW | Keyword match from `warning_words.json` -> "see a doctor right now" + caregiver alert + dashboard flag. Cheap and high credibility. |
| Prescription photo setup | For Nadi specifically this is core value, and the alternative (forms) is what seniors' families will not do | HIGH | Vision model JSON with per-field confidence. See dependency note. |
| Typed fallback for every voice step | Demo must work with no keys and in noisy rooms | LOW-MEDIUM | Required by demo mode. |

### Differentiators (Competitive Advantage)

Aligned with Core Value: **photo -> voice confirmation -> schedule**.

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| **Voice read-back and correction loop** (TTS read-back per medicine; "correct/haan/aamaa" or "500, not 650") | Catches OCR errors on handwritten Indian prescriptions without forms; makes the vision model's mistakes a feature rather than a failure | HIGH | The centrepiece. Correction parsing = deterministic patterns first (numbers, "also afternoon", "N days"), LLM strict-JSON second. Ask rather than guess on low-confidence fields. |
| **Indian prescription notation understanding** (1-0-1, OD/BD/TDS/QID/HS/SOS, AC/PC) | No competitor speaks this; this is the domain moat | MEDIUM | `shorthand.json` + schedule engine. Mostly data and tests. |
| **Brand -> generic + FDC composition matching** (rapidfuzz + metaphone, sound-alike pairs always confirmed) | Indian prescriptions are brand-name based; FDC composition is what makes "which one" answers meaningful | MEDIUM | Quality of `drugs.csv` is the ceiling. Only publishable data. Keep the file small (the sample Rx drugs plus a few dozen common ones). |
| **Duplicate-ingredient caution** (e.g. Dolo + Combiflam both paracetamol) | Visible, memorable, genuinely useful, and cheap once FDC data exists; stays within "caution only" | LOW | Spoken once to the caregiver at confirmation: "Two medicines contain paracetamol — please confirm with your doctor." No advice beyond that. |
| **"Ask Nadi" grounded in this prescription** (which tablet now, days left, food relation, purpose) | Phone companions are generic chat; this answers only from the actual prescription and schedule, so it is safe and useful | MEDIUM | Intent list is fixed; answers come from templates over DB rows, never LLM prose. |
| **Strip check** ("read me the strip": brand spoken -> match -> due now / not due / not on prescription) | Directly attacks the 1.8% medicine-knowledge problem and wrong-tablet errors; very demo-able | MEDIUM | Brand name only, no pill images. In demo, typed brand name works. Reuses the matcher, so incremental cost is small. |
| **Caregiver query by voice** ("Did Amma take her medicines today?") | Answers the caregiver's real anxiety (uncertainty) in one sentence | LOW-MEDIUM | A read over today's dose rows. First-ish item on the cut list because the dashboard covers the same need. |
| **Demo mode with time travel** | Not a product feature, but it is what makes a 4-day build credible to judges who `docker compose up` with no keys | MEDIUM | Required. Time travel must trigger real scheduler/engine paths, not a canned animation. |
| **Plain-phone-call delivery for the patient** | Parity with the category, but crucial for elderly Indians with feature phones | (cost in telephony) | In v1 this is simulated; claim only what is built. |

### Anti-Features (Commonly Requested, Often Problematic)

| Feature | Why Requested | Why Problematic | Alternative |
|---------|---------------|-----------------|-------------|
| Companionship / open-ended chat (Joy Calls, Callie Care style) | The category's headline feature; seems warm | Needs free-form LLM replies to patients, which is a safety risk and contradicts the design rule; also widens the demo story beyond one core flow | Fixed intent list; friendly fixed phrases. |
| Free-form LLM answers to patients | Flexible, "AI-feeling" | Hallucinated medical advice; unpredictable in Tamil/Hindi | Deterministic phrase match, LLM only as intent classifier with strict JSON. |
| Missed-dose, side-effect, stop-medicine guidance | Patients will ask exactly this | Medical advice; liability | "Please ask your doctor or pharmacist." |
| Full drug-drug interaction engine (Medisafe) | Feels more thorough | Needs a licensed interaction DB and clinical validation; false reassurance when it finds nothing | Duplicate-ingredient caution only. |
| Mood / health inference from the voice (CareCall, ElderVoice distress detection) | Impressive; early warning | No validated model; false alarms and false reassurance; no accuracy evidence even from Naver | Warning keywords only. |
| Silence-counts-as-taken or auto-confirm | Makes adherence numbers look better | Falsifies the dashboard and repeats the 99DOTS over-reporting problem | Silence = unconfirmed; show "no response" distinctly. |
| Pill-appearance / pill-photo recognition | Natural extension of strip check | Needs image data and a model with real-world error rates | Brand name from the strip only. |
| Real WhatsApp / SMS fallback, IVR keypad | Reliability and reach | Extra providers, DLT/TRAI complexity, nothing demonstrable in 4 days | Voice-only; roadmap. |
| Refills, tapering doses, prescription-change tracking | Real-life necessity | Breaks schedule-engine determinism | Per-medicine end dates only. |
| Multi-patient caregiver accounts / user auth system | Real families care for two parents | Account model, permissions, more screens | One patient per caregiver in demo. |
| Configurable reminder rules per medicine (custom snooze, custom times) | Power-user request | Many edge cases, test burden, and the schedule engine is the highest-harm component | Meal-time anchors only; editable meal times. |
| Impersonating family or doctor voice | "Familiar voice improves engagement" | Deceptive; against stated design rule | Always announce as automated assistant. |
| Gamification, streaks, adherence scores shown to the patient | Common in apps (Medisafe) | Elderly users may feel judged; adds UI | Caregiver sees counts; patient hears "Thank you". |
| Alert on every single missed dose | Seems safer | Caregiver alert fatigue; ignored alerts | Two consecutive misses (as specced), one alert per incident, plus immediate alert for warning symptoms. |
| Storing real prescriptions or recordings | Debugging, model training | PII and public-repo risk | Photo deleted after confirmation; no recordings. |

---

## Feature Dependencies

```
Patient profile (language, meal times, phones, consent)
    └──required by──> everything below (language drives TTS/STT/phrases; meal times drive the schedule)

Prescription photo
    └──requires──> Vision extraction (JSON + per-field confidence)
                       └──requires──> Drug matcher (drugs.csv, rapidfuzz+metaphone, sound_alike.csv)
                                          └──requires──> Voice/typed confirmation loop (TTS read-back + correction parse)
                                                             └──requires──> Duplicate-ingredient check (needs FDC composition from matcher)
                                                             └──requires──> Schedule engine (needs *confirmed* JSON, not raw OCR)
                                                                                └──requires──> Welcome call
                                                                                └──requires──> Dose call + taken/not-yet/repeat
                                                                                                   └──requires──> Re-call (15 min)
                                                                                                                      └──requires──> Missed-dose count -> caregiver escalation
                                                                                └──requires──> Dashboard (adherence rows, upcoming, alerts)

Schedule engine ──required by──> "which tablet now", "days left", "food relation", strip check "due now/not due"
Drug matcher ───required by──> strip check, "what is it for", "which one" in dose call
Intent layer (phrase match + LLM fallback) ──required by──> dose-call replies, Ask Nadi, caregiver query, warning words
Warning words ──escalates via──> caregiver alert channel (same channel as missed-dose escalation) ──shown on──> dashboard
Demo mode (sample Rx fixtures, typed fallbacks, speechSynthesis, time travel) ──wraps──> all of the above, must be built first
Time travel ──requires──> scheduler abstraction that accepts an injectable clock

Companionship chat ──conflicts──> "intents only, no free-form LLM" safety rule
Silence-as-taken ──conflicts──> trustworthy dashboard / caregiver escalation
Real telephony ──enhances (never replaces)──> simulated phone; both behind one provider interface
```

### Dependency Notes

- **Schedule engine requires the confirmed JSON:** do not generate a schedule from raw OCR. The confirmation loop is the gate; it is also the thing that turns an imperfect vision model into a credible product.
- **Ask Nadi intents require the schedule engine and matcher:** "which tablet now" and "due now / not due" are queries over the same engine, so build those after schedule tests pass. A single "due_at(now)" function should serve dose calls, Ask Nadi, strip check, and the dashboard.
- **Escalation and warning alerts share a channel:** build one `alert` record and one dashboard list; both caregiver-escalation types feed it. Do not build two paths.
- **Time travel requires an injectable clock** from phase 1 onward, or the demo cannot be made honest later. The most common late-stage failure is a scheduler hard-wired to wall-clock time.
- **Language drives three things at once** (TTS voice, STT language, phrase files); choose the language at patient-profile time and thread it everywhere.
- **Intent layer requires `phrases_*.json` per language** before any call flow can be tested in that language; treat phrase files as a first-class deliverable, not a tail task.

---

## Expected UX for Elderly Patients on Calls (research-backed + inferred)

Sources: older-adult dialogue-system studies (Edinburgh, CMU GetGoing, speech-rate regulation study, arXiv older-adult voice assistant errors). Small samples; treat as strong heuristics (MEDIUM).

| Concern | Expected behaviour | How Nadi should implement |
|---------|-------------------|---------------------------|
| **Pace** | Older users prefer slower speech than they speak at; fast TTS is a top complaint | Slow Bulbul pace (pick a slower setting, then A/B by ear); explicit pauses before key facts (medicine name, time) |
| **Listening window** | Older speakers pause more; fixed short windows cut them off | Longer end-of-speech silence timeout (target 4-6 s instead of ~1 s); treat a pause as "still thinking" |
| **One thing per turn** | Menus of at most ~3 items; heavy cognitive load causes errors | Dose call: greet -> medicines -> one question: "Did you take them?" Don't present menus; accept free replies mapped to few intents |
| **Repetition** | Repetition aids retention; users often ask to hear again | Always accept "repeat"; also repeat the key info once without being asked in the welcome call; offer "say 'repeat' if you want to hear again" |
| **Confirmation style** | Explicit confirmation costs turns, implicit risks silent errors | Patient taken-reply: lightly implicit ("Thank you, I've noted that") since low harm. Caregiver setup corrections: explicit read-back after each correction since harm is higher ("So 500 mg, twice a day, 5 days — correct?") |
| **Error recovery** | Recognition errors rise with older speech; no recovery path is the worst case | After one failed recognition, rephrase once more simply, then fall back to "I will call again in a few minutes" and mark unconfirmed. Never loop more than twice |
| **Identity** | Trust matters | Greeting names the family: "This is an automated assistant set up by your family (Rahul)." |
| **Call length** | Short calls get answered; long ones get abandoned | Dose call under ~30 s when everything goes well |

**Confirmation vocabulary (must be validated by a native speaker before it ships; MEDIUM-LOW confidence):**

| Meaning | English | Hindi | Tamil |
|---------|---------|-------|-------|
| Yes / correct | yes, correct, right | haan, ji, theek hai, sahi hai | aamaa, sari, correct |
| Taken | taken, I took it, done | le li, kha li, ho gaya | saappitten, potukitten, eduthukitten |
| Not yet | not yet, later, wait | abhi nahi, baad mein, thodi der mein | innum illa, konjam neram kazhichu, appuram |
| No / wrong | no, wrong | nahi, galat | illa, thappu |
| Repeat | repeat, say again | phir se bolo, dobara | thirumba sollunga, marupadi sollunga |
| Which medicine | which one, what is this | kaun si, ye kya hai | edhu, idhu enna |

Notes: (a) Hindi and Tamil patients often mix English ("tablet", "ok", "taken"); phrase lists should include English loanwords. (b) Honorifics matter: Hindi "aap", Tamil "neenga"; the TTS phrasing should be respectful, not casual. (c) Negation ("illa", "nahi") must be matched before affirmation tokens to avoid mishearing "I did not take it" as taken. (d) Tamil is agglutinative; match on stems/substrings, plus use STT keyterms for brand names.

## What Caregivers Expect From Adherence Views

Sources: McMaster dashboard-framework study, arXiv Adhera caregiver study (72% medication tracking most stressful), patent literature on caregiver dashboards, ElderVoice/Medisafe feature descriptions. MEDIUM.

| Expectation | Notes for Nadi |
|-------------|----------------|
| Answer the question "Did she take it today?" at a glance | A single today panel: each dose slot with status chips (confirmed / pending / missed / no response) |
| Real-time or near-real-time confirmation | Show timestamp of confirmation ("Taken 8:12 am, confirmed on call") |
| Upcoming doses | The next 2-3 slots with medicine names |
| Alerts they can trust | Alerts list with type (missed x2, warning symptom), time, and what Nadi said to the patient; mark each as acknowledged |
| Distinguish "didn't pick up" from "said not yet" from "asked about symptoms" | Different status labels; a refusal and a lapse are not the same thing |
| Few, meaningful alerts | Two-consecutive-miss rule, single alert per incident, immediate alert only for warning words |
| Honest wording | "Confirmed by patient" not "verified"; 99DOTS data shows self-report overstates adherence |
| Overall adherence summary | Simple "6 of 8 doses confirmed today"; a 7-day trend is nice but not required for the demo |
| Privacy comfort | Consent shown; the dashboard says what was recorded (outcomes), not raw audio |

---

## MVP Definition

### Launch With (v1) — essential for a credible demo

The demo is credible if a judge, on a fresh clone with no keys, can do this unbroken: pick a sample Rx -> hear it read back -> correct one field -> see a schedule -> time-travel to a dose -> take the call -> say "taken" -> miss two -> see the caregiver alert on the dashboard -> ask "which tablet now?".

- [ ] Demo mode shell: badge, 3 sample Rx with precomputed vision output (printed, neat handwriting, messy), typed/click fallbacks, speechSynthesis for audio — *the demo cannot exist without it*
- [ ] Patient profile + consent + meal-time defaults — *drives everything*
- [ ] Vision extraction + drug matcher (live when key exists; precomputed in demo) — *core value*
- [ ] Voice/typed confirmation loop with correction parsing, low-confidence-asks — *core value, the differentiator*
- [ ] Schedule engine with unit tests (patterns, AC/PC, SOS, HS, end dates, grouping) — *highest-harm component, and the eval depends on it*
- [ ] Welcome call and dose call with taken / not-yet / repeat / which-one, one re-call — *proves proactive half*
- [ ] Escalation after two consecutive misses to a caregiver alert record + dashboard — *proves the caregiver loop*
- [ ] Warning-symptom words -> "see a doctor right now" + alert + flag — *cheap, shows safety thinking*
- [ ] Ask Nadi core intents: which tablet now, before/after food, what is it for, "I took it", out-of-scope deferral — *proves reactive half*
- [ ] Strip check (typed brand in demo) — *memorable differentiator, reuses matcher and engine*
- [ ] Duplicate-ingredient spoken caution — *cheap, vivid, needs only FDC data*
- [ ] Caregiver dashboard (today status, upcoming, alerts) — *needed to show escalation worked*
- [ ] Time-travel control on an injectable clock — *makes the schedule demonstrable in minutes*
- [ ] Eval script + README — *"deck checked against code"*

### Cut First, In This Order (confirms and extends PROJECT.md)

1. **Real telephony** (Sarvam Samvaad/Exotel) — high effort, TRAI/DLT-style compliance risk, can't be verified by judges without keys. Keep the provider interface stub only if it costs under an hour.
2. **Caregiver voice query** ("Did Amma take her medicines today?") — the dashboard already answers it; if present, make it a typed query over the same data.
3. **Days left** — LOW cost once end dates exist, but it is the first Ask Nadi intent to drop.
4. **Third language depth** — ship English + one of Tamil/Hindi to a polished level; the other gets the same templates and the phrase file, flagged "needs native review" in the README rather than claimed as fully tested. Do not claim language coverage the eval doesn't cover.
5. **LLM intent fallback live path** — keep it behind the interface; deterministic matching alone covers the 30-utterance eval if the phrase files are good.
6. **Welcome-call "safe purpose" detail for every drug** — use a generic "as advised by your doctor" fallback when data is missing.
7. **7-day adherence trend** — today view only.

**Do not cut:** schedule tests, the confirmation loop's correction path, the two-miss escalation, the warning-symptom flow, and demo mode with time travel. Remove any of those and the demo story breaks or the claim becomes dishonest.

### Add After Validation (v1.x)

- [ ] Real outbound telephony with consent and calling-hours rules — after the simulated flow is proven
- [ ] Caregiver voice query and push/SMS notifications — when a real caregiver needs it outside the dashboard
- [ ] Adherence trend/weekly summary message — once there is a week of data
- [ ] More languages (Kannada, Telugu, Marathi, Bengali) — via phrase files and STT/TTS coverage

### Future Consideration (v2+)

- [ ] Clinic/pharmacist entry points and ABDM integration — need partners
- [ ] Refill reminders, tapering — need richer schedule model
- [ ] Multi-patient caregiver accounts — account model
- [ ] WhatsApp / IVR keypad fallback — reach for patients who don't answer unknown calls
- [ ] Missed-call callback ("call Nadi any time") on a real number — pairs with real telephony

---

## Feature Prioritization Matrix

| Feature | User Value | Implementation Cost | Priority |
|---------|------------|---------------------|----------|
| Demo mode + time travel + sample Rx | HIGH | MEDIUM | P1 |
| Patient profile + consent | HIGH | LOW | P1 |
| Prescription photo -> extraction | HIGH | HIGH | P1 |
| Drug matcher (brand -> generic/FDC) | HIGH | MEDIUM | P1 |
| Voice/typed confirmation loop | HIGH | HIGH | P1 |
| Schedule engine (+ tests) | HIGH | MEDIUM | P1 |
| Welcome call | MEDIUM | LOW | P1 |
| Dose call (taken/not-yet/repeat/which one) + re-call | HIGH | MEDIUM | P1 |
| Two-miss caregiver escalation | HIGH | LOW | P1 |
| Warning-symptom escalation | HIGH | LOW | P1 |
| Caregiver dashboard | HIGH | MEDIUM | P1 |
| Ask Nadi: which tablet now / food / purpose / I took it | HIGH | MEDIUM | P1 |
| Out-of-scope deferral | HIGH | LOW | P1 |
| Strip check | HIGH | MEDIUM | P1 |
| Duplicate-ingredient caution | MEDIUM | LOW | P1 |
| Eval script, README | MEDIUM | MEDIUM | P1 |
| Days left | MEDIUM | LOW | P2 |
| Caregiver voice query | MEDIUM | LOW-MEDIUM | P2 |
| LLM intent fallback (live) | MEDIUM | MEDIUM | P2 |
| 7-day adherence trend | LOW | MEDIUM | P3 |
| Real telephony | MEDIUM | HIGH | P3 |
| Companionship chat, mood detection, interaction engine | — | — | Do not build |

**Priority key:**
- P1: Must have for the demo to be credible
- P2: Should have if time remains; cut in the order above
- P3: Roadmap

---

## Competitor Feature Analysis

| Feature | Callie Care / Joy Calls / ElderVoice | Edesy / Iksha Labs | Medisafe | 99DOTS | Nadi approach |
|---------|--------------------------------------|--------------------|----------|--------|---------------|
| Setup | Family signs up; schedules entered | Hospital pushes patient lists | Manual entry (type or pick drug) | Provider enrolls patient | **Photo of prescription + voice read-back/correction** |
| Delivery to the senior | Plain phone call, no app | Phone call | App push notification | SMS + patient must *call in* | Plain phone call (simulated in v1) |
| Dose confirmation | Spoken answer | Spoken answer, tracked | Tap in app | Missed call after each dose | Spoken answer; silence != taken |
| Caregiver loop | Summaries + alerts (ElderVoice); unspecified elsewhere | To the hospital, not the family | Medfriend push (app needed) | Provider SMS then phone call | Dashboard + alert after two misses + warning-symptom alert |
| Understands Indian Rx notation | No | Not documented | No | N/A (fixed TB regimens) | **Yes: 1-0-1, OD/BD/TDS/QID/HS/SOS, AC/PC, brands, FDCs** |
| Q&A about the prescription | General chat | FAQ/appointment style | Static drug info | None | **Grounded intents only (which tablet, strip, days left, food, purpose)** |
| Indian languages | Multilingual claims, India unclear | Hindi/English (Tamil weak) | English-first | Local languages | Tamil, Hindi, English |
| Safety posture | Varies; commentary says no dosing advice | Side-effect escalation | Interaction alerts | Human follow-up | **Defer to doctor/pharmacist; keyword escalation; caution-only duplicates** |

---

## Regulatory / Honesty Flags (affect what may be claimed)

- Outbound AI calls in India are subject to TRAI telecom rules (Edesy markets "TRAI-compliant" campaigns; its own materials say to confirm with your compliance team). Do not claim compliant real calling in the deck. The simulated phone is the honest scope.
- Do not claim adherence "improvement" numbers. The only figures seen (Edesy 35-45%) are vendor testimonials.
- Do not claim safety validation of Tamil/Hindi phrases without a native-speaker check.
- CareCall and ElderVoice-style "distress detection" is not validated anywhere in the sources; Nadi's keyword approach should be described as keyword-based.
- PROJECT.md cites `claude/nadi_opd_research.md` for the 1.8% / 75.2% / 40% statistics. That file is not in this repo, so those figures are unverified in this research and should be labelled "from the project brief" in any deck.

## Sources

**Competitor products (MEDIUM confidence; vendor/press descriptions):**
- Callie Care — tech-insider.org profile, pulse2.com interview, techround.co.uk profile
- Joy Calls / ElderVoice — gamesbeat.com launch coverage, producthunt.com, theresanaiforthat.com (ElderVoice caregiver summaries and alerts), prnewswire.com
- Naver CLOVA CareCall — asiae.co.kr coverage 2021-2025, navercorp.com press releases, futurium.ec.europa.eu
- Edesy — edesy.in/hospital-voicebot, /ai-voice-agent/use-cases/prescription-reminders, city healthcare pages
- Iksha Labs — digitalhealthnews.com
- Khyaal — yourstory.com (2021) and freepressjournal.in; Emoha — Play Store / App Store listings
- Medisafe — mobihealthnews.com (interaction alerts, 2017), healthline, app-store listing

**Adherence evidence (HIGH confidence; peer-reviewed):**
- 99DOTS validation vs urine isoniazid testing (PMC7428900; JMIR mHealth 2020 e16634); Microsoft Research 99DOTS pages; PMC7713673, PMC10313004

**Elderly voice UX (MEDIUM confidence; small studies):**
- Vipperla et al., Spoken Dialogue Interfaces for Older People (Edinburgh); CMU GetGoing (arXiv 1909.01322); speech-rate regulation study (PMC10132265); arXiv 2403.02421 older-adult voice assistant errors; arXiv 1902.04393

**Caregiver views (MEDIUM/LOW confidence):**
- McMaster dashboard framework study (experts.mcmaster.ca); arXiv 2512.03878 Adhera caregiver-burden study; PMC12760666 dispenser pilot (n=7 pairs); PMC12762047 refusal strategies survey

**Not verified / gaps:** Callie Care and Joy Calls caregiver report contents; Edesy Tamil support; Tamil/Hindi phrase lists (author knowledge, needs native review); concrete adaptive listening-window durations (heuristic ranges, tune by ear).

*The research-plan/research-store cache seam was not used in this run; the findings above were gathered via direct web search and are not cached.*

---
*Feature research for: voice-first medication adherence companion for elderly Indian patients*
*Researched: 2026-11-27*
