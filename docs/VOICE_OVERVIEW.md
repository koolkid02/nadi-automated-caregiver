# How Nadi's voice works, end to end

A one-page guide for mentors. Part 1 is for anyone; Part 2 is the detail, checked against the code on 13 Dec 2026.
Diagrams are Mermaid (GitHub renders them). The older, more granular notes are in [VOICE_FLOWS.md](VOICE_FLOWS.md); where the two
disagree, this page follows the code (see "Known gaps in the older docs" at the end).

## Part 1. The idea in plain words

Nadi is a phone call that remembers the prescription. At dose time it rings the patient (an elderly person), speaks in Hindi or
English, listens to the answer ("haan, le li" / "I took it") and writes down what happened. If something is wrong (a missed dose, a
symptom, an urgent word like "chest pain") it tells the caregiver on the caregiver's app, and for an urgent word it also rings the
caregiver's phone.

Three rules shape everything:

1. **Nadi never writes its own medical sentences.** Every line it says is a fixed phrase from a file, with the patient's own
   medicine names filled in. A language model never writes what the patient hears.
2. **Plain rules read the patient first.** Word lists and checks decide what was meant. A model is only a back-up for an unclear
   answer, and it can only pick one item from a short closed list.
3. **Safety is checked before anything else.** An urgent word or a "stop calling me" is handled before Nadi tries to understand
   the rest of the sentence.

### What is real and what is simulated

| Part | Status |
|---|---|
| Telephony | **Simulated.** The "phone" is a web page (`/phone`) and the caregiver phone is another page (`/caregiver-phone`). No real call is placed and no real audio is bridged. |
| Speech to text, text to speech, language model | **Real Sarvam services when a key is set** (Saaras v4, Bulbul, sarvam-105b). With no key the app runs in demo mode: taps instead of voice, recorded Bulbul mp3s for fixed lines, the browser's own voice or a caption for anything else. |
| What Nadi says | **Fixed phrases** (`data/phrases_*.json` and friends). Medicine names, times and the patient's nickname are slot values. |
| What the model may do | Pick one meaning from a closed list for a dose or meal reply the rules could not read, and (on the patient's Ask page only) write an answer that is checked against the prescription before it is shown. Both need a live key. |
| Hindi lines | Written by the team, **not native-reviewed**. |
| Symptom tiers (urgent versus notify) | Product assumptions, **not clinically reviewed**. |

## The big picture

```mermaid
flowchart LR
    S["Scheduler tick<br/>every 5 s"] --> PH
    D["Patient presses<br/>Call Nadi"] --> PH
    PH["Simulated phone<br/>/phone"] --> LI["Listen<br/>(mic opens by itself)"]
    LI --> ST["Speech to text<br/>Sarvam Saaras"]
    ST --> SG{"Safety gate<br/>urgent / stop"}
    SG --> RD["Readers<br/>(word lists)"]
    RD --> CP["Composer<br/>orders the lines"]
    CP --> FP["Fixed phrases"]
    FP --> TT["Bulbul voice<br/>or recorded mp3"]
    TT --> PH
    RD --> RC["Record events<br/>and alerts"]
    SG --> RC
    RC --> CG["Caregiver app<br/>(live updates)"]
```

Reading it left to right: a call starts either from the clock or from the patient. The phone page plays Nadi's voice and then opens
the microphone on its own. The audio goes to Sarvam for a transcript. The transcript meets the safety gate first, then the readers
(which only read, they never speak), then the composer (which only orders fixed lines). The chosen lines are turned into audio, and in
parallel everything that happened is written as events and alerts, which the caregiver app shows live.

## Part 2. The detail

### A. Who starts a call, and what stops one

The heartbeat is `orchestrator.tick` (`app/calls/orchestrator.py`), run by APScheduler every **5 seconds** (`app/main.py`). It keeps
nothing in memory between ticks; it decides from the database and the app clock, so a restart or the demo "time travel" button cannot
double-ring. The gates, in order:

```mermaid
flowchart TD
    T["tick"] --> E1["End stale calls:<br/>ringing > 30 s = no_answer,<br/>active, no turn for 5 min = abandoned"]
    E1 --> E2["Settle dose slots<br/>and scan low stock / missed pattern"]
    E2 --> G1{"Profile saved?"}
    G1 -->|no| X["No call (reason shown<br/>in the demo panel)"]
    G1 -->|yes| G2{"Calls stopped by<br/>the patient?"}
    G2 -->|yes| X
    G2 -->|no| G3{"Call consent given?"}
    G3 -->|no| X
    G3 -->|yes| G4{"Family rules: reminders<br/>on, not in quiet hours?"}
    G4 -->|no| X
    G4 -->|yes| G5{"A dose group due, and<br/>no other call open?"}
    G5 -->|no| X
    G5 -->|yes| R["Create calls row (ringing)<br/>and ring the phone page"]
    T -.->|"always, after the dose step"| EM["Emergency step:<br/>ring timeouts, 5-minute check-backs"]
```

- A dose group is due for a 10-minute grace window after its ring time, so a restart never rings an old slot (`SLOT_GRACE`).
- Nobody answers within 30 s: the call ends `no_answer`. The slot waits and is re-called **once, 15 minutes later**
  (30 minutes if the patient had said "not eaten yet"). A second miss ends in a missed-dose alert (`dose_store.settle`).
  The family can turn the one re-call off.
- Before a confirmed schedule exists, the same tick rings a plain "test" call at meal times. Once a schedule exists, that is retired.
- The emergency step runs after the dose step on every tick and ignores consent, stop flag and quiet hours for the caregiver ring.

### B. One turn of a dose call

The patient either taps a button or speaks. The hands-free loop lives in the browser (`app/web/js/phone_call.js`, `recorder.js`):

- Nadi speaks, then **300 ms later** the microphone opens by itself (so Nadi's own tail is not heard).
- The browser measures the microphone level. Speech starts when the level passes a threshold (at least 3 times the room's noise
  floor, for about 150 ms). It ends after **1.2 s of quiet** (`SILENCE_MS`). A recording is capped at **15 s** and clips under
  300 ms are never uploaded.
- Nobody speaks: after **12 s** the first time and **8 s** later times, the phone sends a "no speech" reply. The third silence in a
  row ends the dose call politely and the dose stays "not yet" (`dose_silence_end`).
- On a dose call Nadi does not listen while it speaks. **Barge-in** (the patient talking over Nadi) exists only on the inbound
  "Call Nadi" call: the mic is open during Nadi's line and Nadi stops when the patient starts.
- Hands-free listening needs a live speech-to-text. With no key, the replies are taps (and demo buttons beside the phone).

```mermaid
sequenceDiagram
    autonumber
    participant P as Phone page
    participant A as /dose-voice
    participant S as Saaras STT
    participant R as Safety then readers
    participant M as sarvam-105b (optional)
    participant C as Advance + composer
    participant T as TTS
    P->>A: audio blob (memory only) + expected version
    A->>S: audio + keyterms (her medicine names)
    S-->>A: transcript
    A->>R: warning word? stop word?
    alt urgent word or stop
        R-->>A: 108 line (or goodbye), alert, end call
    else normal
        R->>R: repeat? which medicine? taken / not yet / eaten?
        opt reader says unclear, key set, meal or medicine step
            R->>M: pick ONE meaning from a closed list
            M-->>R: meaning (a "taken" only becomes a confirm question)
        end
        R->>A: write events and alerts first
        A->>C: dose line, order line, answer, feeling line, next question
    end
    C->>T: fixed lines
    T-->>P: audio + captions
```

What each step really does (all in `app/api/dose.py`, `app/calls/dose.py`):

- **Order of checks:** warning word, then stop word, then (only if the rules cannot read it) the model, then the step's own
  meaning. For a spoken reply the order is: repeat, "which medicine", then the step reader (`_heard_intent`).
- **"I took it but I feel dizzy"** records the dose and also raises the alert. Only a confident "taken" at the medicine question
  counts; a doubt, a question or a stop never records a dose.
- **The model is last and boxed in.** It runs only when a live key exists, the reader said "unclear" and the step is the meal or
  medicine question. The text is scrubbed first (names and phone numbers redacted; refused if digits remain). Any failure means "not
  understood". A model answer of "taken" becomes a confirming question ("Just to be sure: have you taken them?"), never a record.
- **Stale or double submissions** are refused with a 409 (`expected_version` must equal the number of patient turns so far).
- **The conversation steps** are meal, meds, then up to two proactive check-in questions (feeling, walk, water), and an escalate
  step after a symptom (doctor / hospital / no). The stage is rebuilt from `call_turns`, so a reload changes nothing.

### C. Several meanings in one reply (the composer)

`app/calls/compose.py` does not read anything. The existing readers have already run once; the composer orders their fixed lines:

1. the dose outcome line, 2. the order line (only if the refill alert card really exists today), 3. an answer to a question asked in
the same breath (from the patient's own records; an unknown question inside a dose reply is no longer relayed), 4. a feeling acknowledgement.
Then the next question of the call, once. When an order or an answer is present the lines are capped at **3 sentences**, trimming
from the feeling line first. Duplicates are dropped. Safety first: if the words hold an urgent word, a stop word or a non-mild
symptom, nothing is composed and the existing flow runs. The tired / sleepy symptoms are "mild": acknowledged, not alerted.

### D. The welcome call arc

`app/calls/talk.py` (`welcome_step`), routes in `app/api/talk.py` and `app/api/calls.py`. Simulated; fixed lines only.

```mermaid
flowchart TD
    A["Welcome call rings<br/>(setup step 4)"] --> B["Nadi: I am Nadi, an<br/>automated call..."]
    B --> C{"Patient taps<br/>OK, call me"}
    C -->|no, 30 s| M["Missed call.<br/>No consent, nothing else rings"]
    C -->|yes| D["Consent recorded<br/>(a tap only, never by voice)"]
    D --> F["How are you feeling?"]
    F --> G["Reflect-back line<br/>from her answer"]
    G --> H["What happens next:<br/>N medicines, calls around 8:00, 20:00"]
    H --> I["Anything to tell your family?"]
    I -->|yes| J["What should I tell them?<br/>= family_message alert"]
    I -->|no| K["Say stop any time,<br/>call me any time"]
    J --> K
    K --> L["Goodbye, call ends"]
    F -.->|"urgent word"| U["Emergency redirect"]
    F -.->|"symptom"| Y["Alert + doctor / hospital / no"]
```

- It is voice-first after the OK tap. At most **10 patient turns** (`MAX_PATIENT_TURNS`); a normal run is about 4. An unreadable answer
  is asked once more softly, then the call moves on.
- The feeling question is skipped if the check-in system already has today's feeling or the family switched feeling questions off.
- Walk and water are not asked on this call.

### E. The inbound "Call Nadi" flow (listen first)

```mermaid
flowchart TD
    A["Patient presses Call Nadi"] --> B{"Another call open,<br/>or calls off?"}
    B -->|yes| L["Fixed busy / off line,<br/>no call row"]
    B -->|no| C["calls row: inbound, active"]
    C --> D["Listen first, about 2.5 s,<br/>mic already open"]
    D -->|"patient speaks"| E["Whole utterance"]
    D -->|"silence"| F["Hello, this is Nadi.<br/>How can I help you?"]
    F --> E
    E -->|"urgent word"| U["Emergency redirect, call ends"]
    E -->|"symptom"| S["Acknowledge + caregiver alert<br/>+ doctor / hospital / no"]
    E -->|"question"| Q["Ask Nadi router,<br/>fixed answers from her records"]
    Q -->|"unknown, health words"| R["I am not sure. I have asked<br/>your family = alert"]
    Q -->|"unknown, not health"| R2["Sorry, tell me again<br/>(twice), then a kind closer. No alert"]
    E -->|"chit-chat, doctor's decision, rude"| O["Fixed kind redirect.<br/>No alert (info note for a doctor's decision)"]
    E -->|"bye / stop"| G["Goodbye"]
```

Listen-first means Nadi stays silent for `LISTEN_FIRST_MS` = 2500 ms with the microphone open, so a patient who starts talking is not
talked over. This is also the call that supports barge-in. In the inbound call, a question Nadi cannot answer goes to the family only when it is about health (symptom, reaction, doctor, hospital, pain, feeling bad) or is an explicit "tell my son ...". Out-of-scope talk (jokes, news, a request for a diagnosis or dose change, rude words) gets a fixed kind redirect, and anything else unclear is asked again (twice, then a kind closer); neither alerts anyone. On a dose call an out-of-scope remark gets the redirect plus the pending question once. See [ASK_NADI.md](ASK_NADI.md).

### F. A symptom, and an urgent word

A **symptom** (headache, knee pain, dizzy; about 80 entries in `data/symptoms.json`, English, Hindi and Hinglish, negations like
"no headache" ignored, read by `app/symptoms.py`) is handled like this:

```mermaid
flowchart TD
    A["Symptom heard<br/>(not tired / sleepy)"] --> B["Caregiver alert: family_message,<br/>with her words as a quote"]
    B --> C["Nadi: I am letting your<br/>caregiver know"]
    C --> D{"Doctor, hospital,<br/>or no?"}
    D -->|doctor| E["Alert to the caregiver with<br/>the doctor from setup, ask again"]
    D -->|hospital| F["Emergency redirect"]
    D -->|no| G["Okay, back to the<br/>pending question"]
```

If the family cannot see alerts (no caregiver-view consent), Nadi says an honest line instead of "I am letting your caregiver know".
Nadi never diagnoses, and "doctor" and "hospital" only ever mean an alert on the caregiver's phone; **Nadi contacts no doctor or
hospital.**

An **urgent word** (chest pain, breathlessness, a fall, fainting: `data/warning_words.json` and the urgent tier of the symptom file)
skips everything else. The call ends, and the emergency redirect (`app/emergency/*`, all simulated) starts:

```mermaid
flowchart TD
    W["Urgent word heard"] --> G{"Urgent words on AND<br/>caregiver-view consent?"}
    G -->|no| L["Only the 108 line.<br/>No alert, no redirect"]
    G -->|yes| S["Patient hears: I am alerting<br/>Priya now. Stay where you are.<br/>If serious call 108."]
    S --> A["Urgent alert card +<br/>emergency_events row"]
    A --> R["Caregiver phone rings 60 s<br/>(/caregiver-phone)"]
    R -->|accept| C["Connected (simulated),<br/>patient hears: connecting you"]
    R -->|"decline / no answer"| N{"Another contact<br/>in setup step 1?"}
    N -->|yes| R
    N -->|no| U["Unreached: patient told<br/>to call 108, alert raised"]
    C --> K{"Acknowledged?"}
    U --> K
    K -->|yes| Z["All calls stop"]
    K -->|"no"| F["Every 5 min, max 3 rounds:<br/>check-back call to patient,<br/>re-ring contacts"]
    F --> K
```

Timings are constants in `app/emergency/model.py` (`RING_SECONDS` 60, `FOLLOWUP_EVERY` 5 min, `MAX_FOLLOWUPS` 3). The patient's words
travel to the caregiver phone as the alert quote. One emergency runs at a time. The new emergency lines have no committed Bulbul
audio unless generated with a key (see [ALERTS.md](ALERTS.md)).

### H. Recency memory (72 hours)

`app/memory.py`, explained for mentors in [MEMORY.md](MEMORY.md). Nadi remembers only what is already in the database: the symptom
family notes and urgent alerts (`alerts`), the symptom labels of feelings (`activity_events`), the doctor / hospital / no meaning
(`call_turns.intent`) and which items were already followed up (`memory_followups`). Nothing the patient says is stored for this.

```mermaid
flowchart LR
    AL["alerts<br/>(symptom family note,<br/>urgent alert, status)"] --> RC
    AE["activity_events<br/>(feeling + symptom id)"] --> RC
    CT["call_turns<br/>(doctor / hospital / no meaning)"] --> RC
    MF["memory_followups<br/>(asked once)"] --> RC
    RC["recent_context()<br/>last 72 h, fresh / aging"] --> PK["pick_followup()<br/>one item, or why none"]
    PK --> OP["Call opening<br/>after the greeting,<br/>before the first question"]
    OP --> AN["Answer: better / same / unclear"]
    AN -->|better| GL["Glad line, no alert"]
    AN -->|same or worse| SY["Existing symptom flow:<br/>alert (or 'already told')<br/>then doctor / hospital / no"]
    AN -->|unclear or silence| MV["Move on"]
    RC --> CF["call_facts()<br/>this call only"] --> CL["Closing line:<br/>'I have told your caregiver<br/>about your headache.'"]
    RC --> AK["Ask Nadi:<br/>did you tell my son?"]
```

- **Window:** up to 24 h an item is fresh, 24 to 72 h aging, older is ignored.
- **One follow-up per item, one per call.** It is planned when a dose call (first attempt) is answered, when an inbound call opens in
  silence, and on the welcome call before its first question. The line is a fixed phrase (`fu_open*`, `fu_handled*`, `fu_urgent`)
  with the symptom's spoken name (`data/memory_words.json`) and a time word ("this morning", "yesterday") as slots.
- **Answers** are read by word lists (`checkins.followup_meaning`): better, same or worse, or unclear. Better gets the glad line and
  no alert. Same or worse (or any symptom) runs the existing symptom flow; if the same note is already open today the call says
  "I have already told your caregiver about your headache" instead of making a second one. Silence or unclear: the call moves on.
- **An urgent item** is followed up only after the caregiver has acknowledged it, and then only with "I hope you are feeling better".
- **Closing:** after a symptom on the call, if an alert row for it exists, the goodbye becomes "I have told your caregiver about your
  headache. Take care." (`mem_close`, or `mem_close_dose` on the last "not yet"). Without the caregiver-view consent there is no alert
  row, so the line is never said.
- **Ask Nadi** (`memory.told_family`, `memory.what_told`, `memory.told_doctor`) answers from the same rows, with "I have not told
  anyone about that" when there is nothing.
- **Trace:** with `NADI_DEBUG_TRACE=1` each turn records `memory` (items considered, the chosen follow-up, or the reason none).

### G. Worked example

The patient, at the medicine question of a dose call, says: **"I'm feeling good, I took my medicines, and I need to order more."**
This was traced by reading the code; it was not executed for this document (no Python environment was available when writing).

| Step | Who | What it finds |
|---|---|---|
| 1 | Safety gate (`dose.find_warning`, `wants_stop`) | No urgent word, no stop. Normal path. |
| 2 | Dose reader (`dose.dose_meaning`) | `taken` at the medicine step. |
| 3 | Event reader (`events.matched`, phrase lists in `data/event_phrases.json`) | feeling good, took dose, order request ("need more medicine" is in the list). |
| 4 | Symptom reader (`app.symptoms`) | No symptom. |
| 5 | Recorder (`events.process_transcript`) | Writes call events, the feeling activity, and a refill-request alert card. |
| 6 | Feeling reader (`checkins.ack_ids`) | "I'm glad you're feeling good." (`ack_feeling_good`; a second wording exists for variety.) |
| 7 | Dose script (`dose.advance`) | Outcome `taken`, line "Thank you." (on the day's last call: "Thank you. Good night!"). |
| 8 | Composer (`compose.compose`) | Order line allowed because the refill card exists. Ask Nadi's "how many tablets left" answer is skipped, since the order line covers it. Cap of 3 sentences leaves room for the feeling line. |

What Nadi says, in order:

1. "Thank you."
2. "I have asked your family to order more medicines."
3. "I'm glad you're feeling good."

Then the call ends with the dose settled as taken. If a check-in question had been planned it would come last, once; here the feeling
question is skipped because she already volunteered how she feels. Nothing here is free text: all three lines are phrase ids in
`data/phrases_{en,hi}.json`. Hindi gets the Hindi versions of the same ids.

### Design choices

- **Fixed phrases, not generated speech.** Nobody can be told something unsafe or invented; every line can be reviewed, translated
  and pre-recorded. It also makes the no-key demo sound like the live one.
- **Deterministic readers first.** Word lists run in milliseconds, behave the same every time, and can be tested. A model is slower,
  costs money, and can be confidently wrong, so it only helps with an unclear reply and only inside a closed list.
- **A model's "taken" never records a dose.** It only triggers a confirming question.
- **Safety first and short-circuiting.** Urgent and stop words are checked before meaning, and nothing else is composed after them.
- **The database is the memory.** The stage of a call is rebuilt from `call_turns`, ticks are stateless, and writes are one
  transaction per turn, so a restart or a double tap cannot double-ring or double-record.
- **A false alarm is the safe error.** The urgent-word check skips the negation filter on purpose.
- **Honest simulation.** Telephony, the caregiver phone and the "connected" screen say on screen that they are simulated.

### Known gaps in the older docs

Found while checking [VOICE_FLOWS.md](VOICE_FLOWS.md) against the code. This page is correct as of the code; VOICE_FLOWS.md has not
been edited.

- It says the scheduler ticks every 15 s; the code ticks every **5 s** (`IntervalTrigger(seconds=5)` in `app/main.py`).
- It names the ring event `call.ringing`; the code publishes `call.incoming`.
- Several boxes are still marked "(in progress)" (feeling acknowledgements, daily check-ins, wider router). They are built
  (`app/calls/checkins.py`, `app/calls/compose.py`, `app/ask/router.py`).
- It says patient words are never stored in the database. That is true of `call_turns.text` for voice replies, but the patient's
  quote is stored in `call_events.quote`, `activity_events.said_quote` and `alerts.quote` (and in family questions). See
  [DATA_MAP.md](DATA_MAP.md). The docstring of `app/calls/safety.py` also says words are never part of an alert; the other alert
  writers do attach a quote.
- The guarded model answer (checked by `ask_plan.check_answer`) is wired only for the patient's Ask page (`app/api/patient_ask.py`),
  not inside phone calls. Calls use the deterministic Ask Nadi answers and the family relay.
