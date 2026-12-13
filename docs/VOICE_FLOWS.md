# How Nadi's voice agents work

Read from the code on 12 Dec 2026. GitHub renders the Mermaid blocks below; so does https://mermaid.live.

Legend: solid boxes are built and running. Section 5 is the composer for several meanings in one reply.

Rule that shapes every flow: Nadi never writes free-form medical answers. Every spoken line is a fixed phrase or a fact read from
the patient's own records. A model (sarvam-105b) may only pick one meaning from a closed list, or write an Ask Nadi answer that is
checked against the prescription before it is shown, and anything else goes to the family.

## 1. A dose call, from the scheduler to the alert

```mermaid
flowchart TD
    T[Scheduler tick, every 5 s<br/>app/calls/orchestrator.tick] --> G{Gates}
    G -- "no consent / reminders off /<br/>quiet hours on / calls stopped /<br/>another call open" --> X[No call.<br/>Demo panel shows the exact reason]
    G -- ok --> R[Create calls row, state ringing<br/>kind dose or test]
    R --> E[Event stream /api/events<br/>call.incoming]
    E --> P[Simulated phone /phone rings, 30 s]
    P -- not answered --> M[Call ends no_answer<br/>dose_store.settle]
    M --> M1[Retry once after 15 min]
    M1 -- answered --> L
    M1 -- "second miss" --> A1[missed_dose alert<br/>Alerts tab]
    P -- Accept --> O[Nadi opening line<br/>fixed phrase, Bulbul voice, audio cache]
    O --> L[Turn loop, section 2]
    L --> D[Dose settled: taken / not yet / skipped]
    D --> S[dose_events, dose_slots updated<br/>pattern + refill rules run]
```

## 2. One turn inside a call (voice or tap)

```mermaid
sequenceDiagram
    autonumber
    participant Pt as Patient (phone)
    participant API as /api/calls/id/dose-voice or dose-reply
    participant STT as Sarvam Saaras (keyterms = her medicine names)
    participant Safe as Safety check (deterministic)
    participant Read as Meaning reader (deterministic)
    participant LLM as sarvam-105b closed list (only if unclear and key set)
    participant Adv as dose.advance (fixed script)
    participant Rec as process_transcript
    participant TTS as Bulbul TTS (cached)

    Pt->>API: tap, or hold-to-talk audio (kept in memory only)
    API->>STT: audio
    STT-->>API: transcript
    API->>Safe: warning words? stop words?
    alt warning words (chest pain, dil mein dard, fall)
        Safe-->>API: say the 108 line, urgent alert, end the call
        Note over API: "I took it but I feel dizzy" still records the dose
    else stop words
        Safe-->>API: stop_all, no more calls, end the call
    else normal reply
        API->>Read: repeat? which medicine? check-in answer? taken / not yet / eaten?
        Read-->>API: meaning, or "unclear"
        opt unclear and a key exists
            API->>LLM: pick ONE meaning from the closed list
            LLM-->>API: taken_check / not_yet / unknown
        end
        API->>Adv: feeling acknowledgement line <br/>then the next fixed question
        Adv-->>API: Say lines + outcome
    end
    API->>Rec: call_events, activity_events (meal, walk, water, feeling),<br/>alerts: missed_meal, refill_request, profile flag
    API->>TTS: the Say lines
    TTS-->>Pt: audio and captions
    Note over API,Rec: The raw recording is never stored (memory only) and call_turns keeps no patient text for voice replies.<br/>A short quote of what was said IS kept on the records that need one: call_events.quote, activity_events.said_quote,<br/>alerts.quote and family_questions, so the caregiver sees it. The full heard text is also in the dev trace file only with NADI_DEBUG_TRACE=1.
```

## 3. Ask Nadi (patient chat and ask-by-voice)

```mermaid
flowchart TD
    Q[Question typed or spoken] --> U{Urgent words?}
    U -- yes --> W[108 line + urgent alert]
    U -- no --> H{Saved prescription?}
    H -- no --> N[Small talk router: greeting, family note,<br/>food notes, or a line of medicine names<br/>sent on to the typed flow]
    H -- yes --> GR{Bare greeting?}
    GR -- yes --> GG[Greet back, no model]
    GR -- no --> FX["Fixed intents (demo mode):<br/>which now, next call, repeat plan, what for"]
    FX --> RT[ask_router: her_day, her_medicines,<br/>food and mixing, reach family, small talk]
    RT -- known --> AN[ask_answers: read from her records<br/>or from fixed lines]
    RT -- unknown --> LV{Live key?}
    LV -- yes --> MD[Guarded model answer<br/>shown only if check_answer passes:<br/>no off-plan drugs, no new numbers]
    LV -- no --> FM
    MD -- rejected --> FM[I am not sure. I have asked your family.<br/>family_questions row + info alert]
```

## 4. Welcome / setup call

```mermaid
flowchart LR
    S1[Step 4: Start welcome call] --> RING[Welcome call rings /phone]
    RING --> HI[Nadi: Hi, I am Nadi. I am an automated call,<br/>and I am here to take care of you]
    HI --> OK{Patient taps OK?}
    OK -- yes --> C[consent_calls = 1<br/>reminders can now ring]
    OK -- "no answer in 30 s" --> MISS[Missed call, no consent<br/>nothing else can ring]
```

## 4b. Emergency redirect (simulated telephony, built)

An emergency word (chest pain, breathlessness, a fall, fainting) on a call, in the typed chat or in Ask Nadi no longer ends at "see a doctor". The call still ends as today (outcome `warning`; keeping the dose call open would change its state machine), but Nadi says the calm line that names the caregiver and keeps 108, alerts the caregiver, rings the caregiver's simulated phone, and keeps checking on the patient. No real call is placed; the caregiver phone is the page `/caregiver-phone`.

```mermaid
flowchart TD
    W[Emergency word heard<br/>dose.find_warning / is_urgent] --> G{urgent_words on AND<br/>caregiver-view consent?}
    G -- no --> L108[Only the 108 line, as before.<br/>No alert, no redirect]
    G -- yes --> SAY[Patient hears: I'm alerting Priya right now.<br/>Stay where you are. If it feels serious call 108.]
    SAY --> AL[Urgent alert card, quote attached<br/>emergency_events row, status alerting]
    AL --> R1[Caregiver phone rings 60 s<br/>full screen: Nadi URGENT, patient said ...]
    R1 -- Accept --> CON[status connected<br/>patient phone rings: I'm connecting you to Priya now<br/>both screens Connected, simulated]
    R1 -- "Decline / 60 s no answer" --> NX{Another contact<br/>in setup step 1?}
    NX -- yes --> R1
    NX -- no --> UN[status unreached<br/>patient: I couldn't reach your family. Call 108 now.<br/>alert: Could not reach family]
    CON --> ACK
    UN --> FU
    R1 --> FU
    FU[Every 5 min, max 3 rounds:<br/>call the patient: Are you feeling okay? Has someone reached you?<br/>and re-ring the contacts once] --> ACK{Acknowledged?<br/>I'm with her, or the urgent alert handled}
    ACK -- yes --> STOP[status acknowledged: all calls stop,<br/>alert marked handled]
    ACK -- "no, 3 rounds done" --> RES[status resolved: Nadi gives up]
```

The ladder timeouts and the 5 minute check-backs run from the same heartbeat as the dose calls (`orchestrator.tick`, on the app clock, so the demo clock and restarts are safe). The emergency step runs after the dose step and ignores quiet hours and the stop flag for the caregiver ring.

## 5. The composer: one utterance, several meanings (built)

One reply can carry several meanings: "Oh, I am feeling good. I took my medicines, and I need to order more medicines."
Everything is RECORDED as before (dose, activity, call events, the refill alert) and now everything is also SPOKEN. Two
decisions are deliberate:

- **Safety goes first and short-circuits.** An urgent word or a stop word ends the call exactly as before; a (non-mild) symptom
  keeps the symptom flow (alert plus the doctor / hospital / no question). In both cases nothing else is composed.
- **The merger is a deterministic composer, not parallel agents and not a model.** No new reader: the one existing set of
  readers runs once (`events.matched`, `app.symptoms`, `dose.dose_meaning`, the Ask Nadi router) and `app/calls/compose.py`
  only orders, trims and de-duplicates fixed lines. Nothing here writes free text or adds a delay.

```mermaid
flowchart TD
    U[Utterance, already transcribed] --> SG{Safety gate<br/>urgent / stop}
    SG -- hit --> SC[Urgent or stop line, as before.<br/>Nothing else is composed]
    SG -- clear --> SY{Non-mild symptom?}
    SY -- yes --> SF[Symptom flow, as before:<br/>alert + doctor / hospital / no]
    SY -- no --> R[Readers run once, events are recorded<br/>dose, feeling, order alert, call events]
    R --> D[1 Dose outcome line<br/>only at the medicine question,<br/>only a confident taken is recorded]
    R --> O[2 Order line, only if the refill card<br/>exists today: ack_order_request / ack_order_damaged]
    R --> A[3 Answer to a question in the same breath:<br/>Ask Nadi from her records, or<br/>I am not sure. I have asked your family.]
    R --> F[4 Feeling acknowledgement,<br/>rotating variants]
    D --> C[Compose: order 1-2-3-4, drop duplicates,<br/>at most 3 sentences when an order or answer is present<br/>feeling is trimmed first]
    O --> C
    A --> C
    F --> C
    C --> Q[Then the next question of the call, once]
    Q --> T[call_turns log + TTS and captions]
```

Where it runs: the dose-voice reply (`app/api/dose.py`, `_apply_intent`), the welcome check-in's feeling step and the inbound
call (`app/calls/talk.py`). For a dose reply the events are now written in the same transaction, before the lines are chosen,
so the order line can only claim a card that really exists (with no card, for example when the alert write is suppressed,
nothing is claimed). The two new fixed lines are `ack_order_request` and `ack_order_damaged` in `data/phrases_{en,hi}.json`.
A plain "I took it" is never also answered as the question "did I take it?", and an unknown question is passed to the family
only when it really is a question (a question mark or a question word).

Not built on purpose: parallel agents with `asyncio.gather` (the readers take milliseconds, so there is nothing to win) and a
model-written summary (free text on a phone call breaks the no-free-form rule).


## Welcome check-in and the inbound call (SIMULATED)

Nothing here places a real call. After her OK tap (consent) the welcome call becomes a short spoken check-in (about 4 patient
turns, never more than 10, voice-first like a dose call; walk and water are not asked here); the patient can also press "Call Nadi" on the simulated phone. Every line is a fixed phrase; the stage is read back from
`call_turns`, so a reload changes nothing. Engine: `app/calls/talk.py`; routes: `app/api/talk.py`.

```mermaid
flowchart TD
    OK[Welcome greeting + OK tap<br/>consent recorded, consent card removed<br/>from here the page listens after every line] --> F[How are you feeling right now?]
    F --> R[Reflect-back chosen from her answer:<br/>good: glad you feel good / tired: sorry, rest, family told<br/>symptom: symptom flow below]
    R --> NEXT[What happens next, from her saved schedule and meal times:<br/>You have N medicines. I will call you around 8:00 and 20:00.<br/>No schedule yet: your family is still setting up your medicines]
    NEXT --> FAM[Anything to tell your family?]
    FAM -->|yes| WHAT[What should I tell them? -> family_message alert]
    FAM -->|no| CTRL
    WHAT --> CTRL[Control: say stop any time, call me whenever you like]
    CTRL --> BYE[Take care. I will talk to you soon. Call ends]
    F -. unclear .-> RE[One soft re-ask, then move on]
    F -. 10th patient turn .-> BYE
    F -. urgent word .-> EM[Emergency redirect, call ends]
    F -. symptom .-> SYM
    SYM[Sorry... I am letting your caregiver know<br/>real family_message alert] --> ESC{Doctor / Hospital / No}
    ESC -->|Doctor| DOC[Caregiver alert with the doctor from the setup profile] --> ESC
    ESC -->|Hospital| EM
    ESC -->|No| BACK[Okay, your caregiver knows, then the pending question again]
```

```mermaid
flowchart TD
    DIAL[Call Nadi pressed: dialing beat] --> BUSY{Another call open or calls off?}
    BUSY -->|yes| LINE[Fixed busy / off line, no call row]
    BUSY -->|no| OPEN[calls row kind inbound, active]
    OPEN --> LISTEN[Listen first ~2.5 s, microphone open]
    LISTEN -->|patient speaks| UTT[Whole utterance]
    LISTEN -->|silence| HELLO[Hello, this is Nadi. How can I help you?] --> UTT
    UTT -->|urgent word| EM[Emergency redirect, call ends]
    UTT -->|symptom| SYM[Acknowledge + caregiver alert + doctor / hospital / no]
    UTT -->|question| ASKN[Ask Nadi router, fixed answers]
    ASKN -->|unknown| REL[I am not sure. I have asked your family. -> alert]
    UTT -->|bye / stop| END[Goodbye]
```

Symptoms (every call type): `data/symptoms.json` is the one glossary (about 80 symptoms, English, Hindi and Hinglish forms, two
tiers: urgent goes to the emergency redirect, notify tells the caregiver). The call reader, the activity log, chat and Ask Nadi
all read it through `app/symptoms.py`; negated forms ("no headache", "sar dard nahi") never match. A symptom on a dose call
gets the fixed alert line and the closed doctor / hospital / no question instead of the dose question; a dose "taken" in the
same sentence is still recorded. The tiers are product assumptions and must be reviewed by a clinician before any real use.
Nadi never diagnoses or advises treatment, and never contacts a doctor or a hospital: it alerts the caregiver.
