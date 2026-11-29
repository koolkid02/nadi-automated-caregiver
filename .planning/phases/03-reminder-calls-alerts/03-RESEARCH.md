# Phase 3: Reminder Calls & Alerts - Research

**Researched:** 2026-11-29
**Domain:** In-process scheduled outbound "dose calls" on a simulated browser phone, deterministic reply parsing, escalation state, SQLite idempotency, caregiver dashboard (FastAPI + plain JS)
**Confidence:** HIGH (everything here is built on code read this session; no new libraries, no live Sarvam calls)

<user_constraints>
## User Constraints (from CONTEXT.md)

User instruction (CONTEXT header): keep it **basic**. This phase gets the smallest build that makes the reminders real.

### Locked Decisions

**Dose calls**
- **D-01:** **One dose call per ring group.** A ring group is the saved schedule's (day, meal, phase) group: before-food rings at meal -30, after-food and food-independent ones at meal +30, bedtime at bedtime (02-CONTEXT D-05..D-08, D-17).
  - The call names each medicine due, how many and the food relation, then asks "Have you taken them?"
  - The wording is a fixed template in `data/phrases_{en,hi}.json`. The LLM never writes what the patient hears.
- **D-02:** **Answers are kept basic.** "Taken" ("haan", "le li", "le liya", "yes", "done") is recorded as taken for every medicine in that call, and Nadi replies "Thank you."
  - "Not yet" ("abhi nahi", "later") schedules one re-call 15 min later.
  - Silence, no answer, decline or an unclear reply is **never** recorded as taken.
  - After 2 unclear replies, tap buttons are offered: Taken / Not yet.
  - Tap buttons are always available alongside the mic.
  - Reuse the existing utterance parser and phrase lists. The LLM fallback stays off for dose calls (deterministic only) to keep this basic and safe.
- **D-03:** **Missed slots and escalation.**
  - A slot is missed when its dose call and its one re-call both end without "taken". A declined or unanswered dose call counts like "not yet": it gets the single re-call.
  - Two consecutive missed slots produce exactly one alert per incident, reusing the `alerts` table from 02.1-03. The alert goes to the dashboard plus a simulated caregiver notification (the existing toast).
  - The incident resets after the next "taken".
- **D-04:** **Safety first on every reply.**
  - Warning words (`data/warning_words.json`: breathing trouble, chest pain, swelling, bleeding, fainting, in en and hi) are checked **before** any other parsing on every dose-call reply and every setup-call reply.
  - A match gets "Please see a doctor right now. If it is serious, call 108.", a caregiver alert and a dashboard flag.
  - The dose is not recorded as taken because of it.
- **D-05:** **"Stop calling me" / "band karo"** on any call stops all calls, notifies the caregiver, and ends the call. It reuses the 02.1-03 stop flag.

**Scheduler and restart safety**
- **D-06:** **The existing single in-process 5 s tick places dose calls and re-calls.** Rings are computed from the saved schedule by `app/schedule/engine.py`, and nothing is persisted as an APScheduler job.
  - A UNIQUE key per (patient, ring group, slot time, attempt) makes each call ring at most once, so restarts and time travel are idempotent (INFRA-04).
  - `coalesce` and `misfire_grace_time` behave as in Phase 1.
  - One uvicorn worker only.
- **D-07:** **Time travel lands on the next dose or re-call** (Phase 1 D-10: "next event"), from the Demo controls panel built in 02.1-05.
  - Reset clears call, adherence and alert records and keeps the profile and saved schedule (Phase 1 D-11, 02-CONTEXT discretion).

**Dashboard**
- **D-08:** **"Today's doses" card.** Each saved ring group for today shows "confirmed by patient on call", pending, missed or no response. It never says "verified". It refreshes over SSE.
- **D-09:** **"Alerts" card.** It lists missed-dose incidents, warning symptoms, opt-out and setup refusal (02.1-03), each with an **Acknowledge** button. An acknowledged alert stays listed as acknowledged.
  - Gated by the caregiver-view consent the same way as Phase 1 PROF-03, except that the setup-refusal card stays as 02.1-03 built it.

### Claude's Discretion
- How the dose-call state is modelled: a call row of kind `dose` versus `recall`, and an adherence table.
- Exact en and hi wording. Hindi is labelled "not native-reviewed". New fixed lines need Bulbul mp3s via `scripts/pregen_audio.py`; the developer approves this at the last plan's checkpoint.
- Whether the Phase 1 "test call" at meal slots is retired once dose calls exist. Default: retire it from the tick once a confirmed schedule exists, keep it only when none exists.

### Deferred Ideas (OUT OF SCOPE)
- Meal small-talk, "which one? / repeat", Ask Nadi (v2)
- LLM fallback on dose calls (kept deterministic for now)
- Real telephony and SMS (v2)
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CALL-07 | A dose call names each medicine due, how many, food relation; "taken" gets "Thank you" and is recorded | `dose_slots.items_json` snapshot + templated `dose_open` line (Pattern 3); `dose-reply` route records taken in the same transaction as `end_call` (Pattern 5) |
| CALL-08 | "Not yet" gets one re-call after 15 minutes | `recall_at = attempt-1 ended_at + 15 min`, placed by the tick (Pattern 2, 4) |
| CALL-10 | Silence/unclear is never taken; after 2 unclear replies tap buttons | `dose_meaning` whitelist-only "taken" (Pattern 6); unclear count derived from `call_turns`; taps always rendered, hint line on 2nd unclear |
| CALL-11 | "stop calling me" / "band karo" stops all calls, caregiver notified | shared `stop_all()` helper reusing `stop_calls()` + `add_alert()` (Pattern 7) |
| ESC-01 | Slot missed when dose call and re-call both end without "taken" | `settle()` state machine over `dose_slots` (Pattern 4) |
| ESC-02 | Two consecutive missed slots raise one alert per incident | streak query + `app_state['missed_incident']` flag, same transaction as the slot transition (Pattern 4) |
| SAFE-01 | Warning words checked first on every reply; 108 line, alert, dashboard flag | `find_warning()` runs before `dose_meaning`; also hooked into `setup-voice` (Pattern 7) |
| DASH-01 | Today's doses as confirmed / pending / missed / no response (never "verified") | `GET /api/doses/today` joining engine groups with `dose_slots` (Pattern 8) |
| DASH-03 | Alerts (missed doses, warnings, opt-out, refused consent) with Acknowledge | `GET /api/alerts`, `POST /api/alerts/{id}/acknowledge`, Alerts card (Pattern 8) |
| INFRA-04 | State survives restart; no dose call fires twice | stateless tick + partial unique index `ux_calls_dose (group_id, attempt_no)`; restart tests (Pattern 2, Validation notes) |
</phase_requirements>

## Project Constraints (from CLAUDE.md)

Extracted from `/Users/yash/WisprFlow Challenge/.claude/CLAUDE.md` [CITED: .claude/CLAUDE.md]. The planner must verify compliance.

- `docker compose up` must start on a fresh clone with NO API keys (demo mode). Treat empty-string env as "no key".
- Public repo, no secrets; never read `.env`; no live Sarvam calls from the executor (the developer runs pregen).
- **Honesty:** only claim what is built. Nothing in the UI, README or deck may say real calls happen (simulated in-browser phone only), or that doses are "verified" (only "confirmed by patient on call").
- Python 3.11, FastAPI, plain HTML/JS on 8000, APScheduler in-process, **exactly 1 uvicorn worker**, SQLite WAL, stdlib `sqlite3` (no ORM).
- Rebuild state from SQLite at startup (here: the tick is stateless, so there is nothing to rebuild; see Pattern 2). `coalesce=True`, `misfire_grace_time` as already configured in `app/main.py`.
- **Fixed intents + templated phrases only; no free-form LLM output to patients.** The LLM is OFF on dose calls (D-02).
- PII: Presidio scrub before any external LLM. Dose calls send nothing to an LLM, so no new PII path. Do not store transcripts.
- Hindi is labelled "not native-reviewed"; Hindi/English only for v1.
- GSD workflow: file edits go through a GSD command (planner/executor), not directly. This research makes no code edits.

## Summary

Phase 3 is mostly wiring on top of three things that already exist and work: the single 5 s `tick()` (`app/calls/orchestrator.py`), the pure ring engine (`app/schedule/engine.py`, `store.med_specs`), and the setup-call interaction pattern (versioned turns, option taps, hold-to-talk, `end_call` claim, SSE doorbell). The `calls` table already has unused `group_id` and `attempt_no` columns [VERIFIED: app/db/schema.sql:37-38 `group_id INTEGER,` / `attempt_no INTEGER,`], and the `alerts` table already has `acknowledged_at` [VERIFIED: app/db/schema.sql:140 `acknowledged_at TEXT`]. The warning-word and stop-intent data files exist but are stubs that nothing reads yet (grep: `warning_words` is only loaded in `loader.py`).

The recommended model is **one new table, `dose_slots`** (one row per ring group per day, holding status, the recall time and a snapshot of what was said), plus **`calls` rows of kind `dose` with `attempt_no` 1 or 2** protected by a **partial unique index** `(group_id, attempt_no) WHERE kind = 'dose'`. Dose call rows set `slot_at = NULL`, so the old `ux_calls_slot (patient_id, kind, slot_at)` index (which would wrongly collide two groups that ring at the same instant, e.g. dinner-after at 21:00 and bedtime 21:00) never applies to them [VERIFIED: probe on sqlite 3.51.1: NULL `slot_at` rows with the old index plus the partial index insert/ignore exactly as intended]. All state transitions (`calling` -> `waiting` -> `taken|missed|no_response|stopped`) are guarded `UPDATE ... WHERE status = ...` calls whose rowcount decides who owns the effect, and every effect (alert, incident flag, event) is written in the same transaction as the transition, so a restart or double submit cannot lose or duplicate anything.

The smallest correct reply path is a new pure module (`app/calls/dose.py`) with three deterministic functions run in a fixed order on every reply: `find_warning` (SAFE-01, first) -> `wants_stop` (D-05) -> `dose_meaning` (taken / not_yet / unclear, **whitelist-only for taken**). New routes `dose-reply` and `dose-voice` mirror `setup-reply` / `setup-voice`; `phone.js` generalises `renderActiveSetup` by kind. The tick gains a dose path that replaces the test call once a schedule exists. The dashboard gains a Today's doses card and an Alerts card with Acknowledge.

**Primary recommendation:** Build `dose_slots` + `dose.py` first (pure, unit-tested), then the tick/settle/escalation shell with restart tests, then routes + phone.js, then dashboard, and leave the developer-run Bulbul pregen as the last checkpoint. Five small plans, no new dependencies.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Deciding when a dose call / re-call is due | API / Backend (tick) | Database | Rings are derived from DB schedule + app clock; nothing in memory (D-06) |
| Once-only ring guarantee | Database | API / Backend | Unique index + guarded UPDATE is the only restart-safe guard |
| Parsing "taken / not yet / stop / warning" | API / Backend (pure module) | — | Deterministic, no LLM, unit-testable; browser never decides meaning |
| What Nadi says | API / Backend (`Say[]` from phrases) | Browser (plays audio / browser voice) | Server-driven turn contract (`turns.py`) |
| Missed-slot and escalation logic | API / Backend | Database | Needs transactional exactly-once semantics |
| Simulated phone UI, taps, hold-to-talk | Browser | — | `phone.js` renders turns the server sends |
| Today's doses / Alerts cards | Browser (render) | API / Backend (status derivation, consent gate) | Server does all time/status maths, JS only lays out (as `upcoming.js` does) |
| Consent gating of adherence data | API / Backend | — | `consent_caregiver_view` checked server-side as in `/api/calls/recent` |
| Audio for dose lines | CDN/Static (committed mp3) | Backend (TTS cache) | No-key judges hear only committed Bulbul files |

## Standard Stack

### Core (all already in the repo; no installs)

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python / FastAPI | 3.11 / 0.165.0 | Routes, auto-discovered routers in `app/api/` | Existing app [CITED: .claude/CLAUDE.md] |
| APScheduler | 3.11.3 | The one `tick` interval job (5 s) | Already configured; **no new jobs** [VERIFIED: app/main.py `scheduler.add_job(tick_job, IntervalTrigger(seconds=5), id="tick", max_instances=1, coalesce=True, misfire_grace_time=5, replace_existing=True)`] |
| stdlib `sqlite3` | container Python 3.11 | `dose_slots` table, partial unique index | Existing pattern; partial indexes need SQLite >= 3.8 |
| pydantic | 2.14.4 | Request bodies (`extra="forbid"`) | Existing pattern (`SetupReplyIn`) |
| rapidfuzz / jellyfish / presidio | — | **Not used in this phase** | Dose parsing is whitelist + token-run matching only |

### Supporting
None. Reuse `app.rx.utterance.normalise` for text normalisation, `app.rx.readback.fill`, `app.refdata.loader.phrase`, `app.db.repo.{stop_calls, calls_stopped, add_alert, recent_alerts}`, `app.calls.orchestrator.{end_call, expire_ringing}`, `app.schedule.engine.{rings_between, group_rings, upcoming}`, `app.rx.store.{active_medicines, med_specs}`.

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| New `dose_slots` table | Only `calls` rows + derive everything | Today's card and the streak query become joins over call history; the recall time and "what was said" snapshot have no home. One small table is simpler and testable |
| `kind='dose'` for both attempts | `kind='recall'` for attempt 2 | Two kinds means every `kind == ...` branch (phone.js, routes, outcome text) doubles. `attempt_no` carries the difference |
| Alter `alerts` (add `slot_id`/incident columns) | `app_state['missed_incident']` flag | `ALTER TABLE` cannot be done idempotently from `schema.sql` on existing volumes; a new table or app_state key needs no migration |

**Installation:** none. **Version verification:** not applicable (no new packages).

## Package Legitimacy Audit

No external packages are added in this phase. Audit not applicable.

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

## Architecture Patterns

### System Architecture Diagram

```
                  5 s APScheduler job  /  POST /api/demo/time-travel ("Next slot")
                                   |
                                   v
 clock.now() ----------------> tick(db_path, bus, now, providers, ref)
                                   |
        1. expire_ringing()  (ringing>30s -> no_answer, active>5min -> abandoned)
        2. settle()          (ended dose calls -> slot: waiting / missed / no_response; escalation)
        3. guards: no profile | calls_stopped | no consent  -> return reason
        4. busy? (any ringing/active call) -> return "busy"
        5. pick ONE due item, earliest first:
             a. waiting slot with recall_at <= now (<= grace)   -> attempt 2
             b. engine group with at in (now-GRACE, now],
                at >= schedule start, no dose_slots row yet     -> attempt 1
             c. no schedule at all -> legacy test call at meal slot
        6. one transaction: INSERT dose_slots (OR IGNORE) + INSERT calls kind='dose'
              (group_id, attempt_no, slot_at NULL)  -> UNIQUE(group_id, attempt_no) decides who rings
        7. COMMIT, then telephony.place_call(...) -> bus "call.incoming"  -> phone.js rings
                                   |
 Patient taps Answer -> POST /api/calls/{id}/answer  (kind dose: opening turn from dose_slots.items_json)
                                   |
 Patient taps / holds mic -> POST /api/calls/{id}/dose-reply | dose-voice   (async def)
        in order:  find_warning -> wants_stop -> dose_meaning
        warning : alert + 108 line, end call ("warning")
        stop    : stop flag + alert + goodbye, end call ("stopped"), slot 'stopped'
        taken   : end call ("taken"), slot 'taken', clear incident, "Thank you."
        not_yet : end call ("not_yet"), settle -> slot 'waiting' (recall_at = ended_at + 15 min)
        unclear : turn rows only; ask again; tap hint from 2nd unclear
                                   |
 all effects committed together, THEN bus.publish(call.ended | dose.changed | alert.created)
                                   |
 Dashboard (SSE doorbell -> refetch):  Today's doses card  /  Alerts card + Acknowledge
```

### Recommended Project Structure
```
app/
├── calls/
│   ├── dose.py           # NEW pure: DoseItem, lines/turns, find_warning, wants_stop, dose_meaning, tap labels
│   ├── dose_store.py     # NEW SQL: due(), place(), settle(), escalate(), next_event(), today_view(), current_turn()
│   ├── safety.py         # NEW (or inside dose_store): stop_all(), raise_warning() shared by dose + setup routes
│   └── orchestrator.py   # EDIT: tick dose path, next_event_after() delegates to dose_store
├── api/
│   ├── dose.py           # NEW router: dose-reply, dose-voice, /api/doses/today, /api/alerts, ack
│   ├── calls.py          # EDIT: phone_state + answer_call branch on kind 'dose'; WR-04 kind guards
│   ├── chat.py           # EDIT (small, after the CR-01/CR-02 fixer lands): warning + stop check in setup_voice
│   └── demo.py           # EDIT: reset deletes dose_slots + incident flag; generic stopped hint
├── db/schema.sql         # EDIT: dose_slots table + ux_calls_dose partial index
├── rx/demo_walk.py       # EDIT: dose_call_lines(data_dir, lang) for pregen
└── web/js/{phone,dashboard}.js, css/app.css   # EDIT: kind-generalised call card; two cards
data/{phrases_en,phrases_hi,intents_en,intents_hi,warning_words}.json   # EDIT: wording + coverage
scripts/pregen_audio.py   # EDIT: add dose_call_lines to the generation set
```

### Data model (new, idempotent: `CREATE ... IF NOT EXISTS` needs no migration on an existing volume)

```sql
-- One row per ring group per day: the adherence record. Final statuses: taken, missed, no_response, stopped.
CREATE TABLE IF NOT EXISTS dose_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL,
    group_key TEXT NOT NULL UNIQUE,            -- "2026-11-29|breakfast|after" (meal day IST | meal | phase)
    day TEXT NOT NULL,
    meal TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('before', 'after', 'at')),
    ring_at TEXT NOT NULL,                     -- UTC iso, microseconds (same format as calls.created_at)
    items_json TEXT NOT NULL,                  -- [{"name":"Dolo 650","count":1.0,"form":"tablet"}], snapshot at first ring
    status TEXT NOT NULL CHECK (status IN ('calling', 'waiting', 'taken', 'missed', 'no_response', 'stopped')),
    recall_at TEXT,                            -- set when status becomes 'waiting'
    settled_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dose_slots_status ON dose_slots (status, recall_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_calls_dose ON calls (group_id, attempt_no) WHERE kind = 'dose';
```

`calls` columns reused as-is: `kind='dose'`, `group_id = dose_slots.id`, `attempt_no` 1|2, `slot_label` like `after breakfast` (shown in the call log as "After breakfast dose call"), `slot_at = NULL`. Call `outcome` values for dose calls: `taken`, `not_yet`, `warning`, `stopped`, plus the existing `no_answer`, `declined`, `abandoned`.

`app_state['missed_incident']` (JSON `{"alert_id": n, "at": iso}`) is the open-incident flag; deleted when any slot resolves `taken` and on demo reset.

### Pattern 1: Pure dose module, mirror of `setup.py`
**What:** `app/calls/dose.py` has no clock, DB or network. It takes `ref: ReferenceData` and returns `Say` lists / meanings, exactly as `setup.py` does for the setup call. Use `phrase(ref, lang, id)` + `readback.fill`, not `readback.line` (which needs a `Ctx` with matcher). Replicate the count logic of `readback._count_phrase` (one/half/2-4 words/many) in a small private helper; scheduled medicines are tablet or capsule only (unsupported forms get no rings, `schedule`: `unsupported_reason` rows have no spec), so default any other form to the tablet wording.
**Dose call line (fixed template):** `dose_open` = "Hello, this is Nadi. It's time for your medicines: {items}, {when}. Have you taken them?" where `{items}` = `join_and([fill(dose_item, name=..., count=...)])` and `{when}` reuses `setup_when_before` / `setup_when_after` / `setup_when_bedtime` + `meal_*` (the logic of private `setup._when`; copy the five lines, do not import a private name).
**Phrases to add (both languages, same `{slot}` names; the loader enforces identical id sets and slot sets [VERIFIED: app/refdata/loader.py:143-171]):**

| id | en | slots |
|----|----|-------|
| `dose_open` | Hello, this is Nadi. It's time for your medicines: {items}, {when}. Have you taken them? | items, when |
| `dose_recall_open` (recommended) | This is Nadi again. Have you taken your medicines now: {items}, {when}? | items, when |
| `dose_item` | {name}, {count} | name, count |
| `dose_taken` | Thank you. | — |
| `dose_not_yet` | Okay, I'll call you again in 15 minutes. | — |
| `dose_not_yet_final` | Okay. Please take them when you can. Goodbye. | — |
| `dose_ask_again` | Have you taken your medicines? Please say taken, or not yet. | — |
| `dose_tap_hint` | You can also tap Taken or Not yet on the screen. | — |
| `dose_warning` | Please see a doctor right now. If it is serious, call 108. | — |
| `alert_missed_doses` | {patient} has missed two doses in a row. Please check on them. | patient |
| `alert_warning` | {patient} mentioned a warning sign on a call. Nadi told them to see a doctor right now. | patient |
| `alert_stop_calls` | {patient} asked Nadi to stop calling. Nadi will not call. | patient |

Stop goodbye: **reuse the existing `setup_refused`** ("Okay, I won't call you. I'll let your family know. Goodbye." [VERIFIED: data/phrases_en.json:83]); its audio is already committed, so no new asset. Hindi wordings are authored by the executor and labelled not native-reviewed (existing convention). Never put the patient's words or the symptom into an alert message.
**Tap labels** (code constant like `SETUP_LABELS`): en `Taken` / `Not yet`, hi `ले ली` / `अभी नहीं` (not native-reviewed); option ids `taken`, `not_yet`.

### Pattern 2: Stateless tick + DB uniqueness (INFRA-04, D-06)
Nothing is remembered in memory, nothing is an APScheduler job. After a restart the next tick recomputes due items from `active_medicines` + the persisted clock offset + `dose_slots`. The "rebuild jobs from SQLite at startup" rule in CLAUDE.md is satisfied by construction (there are no jobs to rebuild).

Due-item selection (pure function over rows, so it is unit-testable without I/O):
1. `waiting` slot with `recall_at <= now` and `now - recall_at <= SLOT_GRACE` -> attempt 2 for the earliest such slot.
2. Else engine groups: `group_rings(rings_between(specs, meals, now - SLOT_GRACE, now + 1 microsecond))`, keep `at >= schedule_start` (earliest `medicines.created_at` among active medicines; Pitfall 8), skip groups whose `group_key` already has a `dose_slots` row, take the earliest.
3. A `waiting` slot older than `recall_at + SLOT_GRACE` is finalised by `settle()` (as `missed` / `no_response`), never rung late.
4. If `specs` is empty (no confirmed schedule, or only SOS/unsupported rows) keep the existing test-call path unchanged (CONTEXT discretion default).

Placement is one transaction: `INSERT OR IGNORE INTO dose_slots ...`, then `INSERT OR IGNORE INTO calls (..., kind='dose', group_id, attempt_no, slot_at=NULL, state='ringing')`; `cur.rowcount == 1` means this tick owns the ring; `UPDATE dose_slots SET status='calling' WHERE id=? AND status IN ('calling','waiting')`; commit; only then `place_call` (the existing "publish after commit" rule from the orchestrator docstring). A crash between commit and publish leaves a `ringing` row that `phone.js` re-reads via `syncState` on reconnect, or that expires to `no_answer` and gets its re-call: nothing is lost and nothing rings twice.

`SLOT_GRACE` (10 min) and `RING_TIMEOUT`/`ACTIVE_TIMEOUT` stay as they are [VERIFIED: app/calls/orchestrator.py:29-32 `RING_TIMEOUT = timedelta(seconds=30)` / `SLOT_GRACE = timedelta(minutes=10)` / `ACTIVE_TIMEOUT = timedelta(minutes=5)`]. `tests/test_tick.py` pins `SLOT_GRACE == timedelta(minutes=10)`, so do not change it.

### Pattern 3: Snapshot what was said
`dose_slots.items_json` is written at the first ring from the engine group + `active_medicines` rows (`name = matched_brand or brand`, `count` from the group item, `form`). Later attempts, the phone-state re-read after a restart, and the dashboard all use the snapshot, so a schedule change mid-call cannot change the sentence or the card. Names are only ever slot values filled by `fill` (threat T-02-08 pattern).

### Pattern 4: `settle()` is the only place a slot changes status (idempotent, event-returning)
```python
# app/calls/dose_store.py (sketch; names are recommendations)
RECALL_AFTER = timedelta(minutes=15)
FINAL = ("taken", "missed", "no_response", "stopped")

def settle(conn, now) -> list[tuple[str, dict]]:
    """Move slots forward from what the calls table says. Returns events to publish AFTER the caller commits."""
    events = []
    # a) slots whose newest dose call has ended
    for slot in conn.execute("SELECT * FROM dose_slots WHERE status = 'calling'").fetchall():
        call = conn.execute(
            "SELECT * FROM calls WHERE kind='dose' AND group_id=? ORDER BY attempt_no DESC LIMIT 1", (slot["id"],)
        ).fetchone()
        if call is None or call["state"] != "ended":
            continue
        if call["outcome"] == "taken":
            events += _finish(conn, slot, "taken", now)
        elif call["outcome"] == "stopped":
            events += _finish(conn, slot, "stopped", now)
        elif call["attempt_no"] == 1:
            recall = (_parse(call["ended_at"]) + RECALL_AFTER)
            conn.execute("UPDATE dose_slots SET status='waiting', recall_at=? WHERE id=? AND status='calling'",
                         (_iso(recall), slot["id"]))
            events.append(("dose.changed", {}))
        else:
            events += _finish(conn, slot, _miss_kind(conn, slot["id"]), now)   # missed | no_response
    # b) waiting slots whose recall window has passed
    ...  # status='waiting' AND recall_at < now - SLOT_GRACE  -> _finish(... _miss_kind ...)
    # c) calls stopped: waiting slots become 'stopped'
    return events

def _finish(conn, slot, status, now):
    cur = conn.execute("UPDATE dose_slots SET status=?, settled_at=? WHERE id=? AND status IN ('calling','waiting')",
                       (status, _iso(now), slot["id"]))
    if cur.rowcount != 1:            # someone else already settled it: no second effect
        return []
    events = [("dose.changed", {})]
    if status == "taken":
        conn.execute("DELETE FROM app_state WHERE key = 'missed_incident'")         # incident resets (D-03)
    elif status in ("missed", "no_response"):
        events += _escalate(conn, now)
    return events
```
`_miss_kind`: `no_response` when neither attempt has a `speaker='patient'` turn (nobody ever replied: `no_answer`, `declined`, `abandoned` both times); otherwise `missed`. Both count as missed slots for ESC.

`_escalate(conn, now)` (exactly one alert per incident):
```python
rows = conn.execute("SELECT status FROM dose_slots WHERE status IN ('taken','missed','no_response') "
                    "ORDER BY ring_at DESC, id DESC").fetchall()
streak = 0
for r in rows:
    if r["status"] == "taken": break
    streak += 1
open_ = conn.execute("SELECT 1 FROM app_state WHERE key = 'missed_incident'").fetchone()
if streak >= 2 and not open_:
    alert_id = add_alert(conn, "missed_doses", fill(phrase(ref, lang, "alert_missed_doses"), patient=name), now_iso)
    conn.execute("INSERT INTO app_state (key, value) VALUES ('missed_incident', ?)", (json.dumps({"alert_id": alert_id, "at": now_iso}),))
    return [("alert.created", {...})]
return []
```
Ordering by `ring_at` (not resolution time) keeps "consecutive" meaning chronological even if a re-call finishes after the next group rang. `stopped` slots are not counted. A third, fourth... miss adds no alert (flag still open); the next `taken` clears the flag, so a later incident alerts again. Acknowledging an alert does not reset the incident (only "taken" does, D-03).

`settle()` is called (a) every tick right after `expire_ringing`, (b) inside each reply route in the same transaction as `end_call`, (c) by the Today's doses route before reading. It is idempotent, so any of them racing is harmless.

### Pattern 5: Reply routes mirror `setup-reply` / `setup-voice` (async def!)
- `POST /api/calls/{call_id}/dose-reply` body `{option_id: "taken"|"not_yet", expected_version}`, `extra="forbid"`, `max_length` on option id (reuse the `SetupReplyIn` shape). 
- `POST /api/calls/{call_id}/dose-voice` multipart `audio` + `expected_version`; same guard order as `setup_voice`: Content-Length required (411), size caps (413), call checked **before** the body is parsed, MIME whitelist (415), version checked before audio is sent to STT, audio kept in memory only, transcript returned once as `heard` and **never stored** (call_turns.text NULL, `intent_source='stt'`). Copy the guard order, do not refactor `chat.py` (the fixer is editing near it).
- `version` = number of `call_turns` rows for the call (reuses `TurnOut.version`); a stale value is a 409. No extra state table is needed for the unclear counter: `SELECT COUNT(*) FROM call_turns WHERE call_id=? AND speaker='patient' AND intent='unclear'`.
- Terminal answers claim the call with `end_call(conn, call_id, outcome, now, ("active",))` first; rowcount 0 -> 409. Then write the two turn rows (`_call_turn_rows` pattern; catch `sqlite3.IntegrityError` from `ux_turn_seq` as a 409 so a double-tap cannot 500), call `settle()`, commit, then publish.
- **Use `async def` for every route that writes.** FastAPI runs plain `def` handlers in a thread pool (e.g. `recent_calls` and `get_setup_status` are `def`); a threadpool writer can interleave with the event-loop tick. The guarded `UPDATE ... WHERE status=...` transitions protect correctness either way, but `async def` keeps the same single-thread discipline the existing writers (`setup_reply`, `decline_call`) use.
- Tap hint: on the 2nd and later unclear reply append `dose_tap_hint` (mirrors `setup._unclear`); taps are rendered on every dose turn anyway (D-02 "always available").

### Pattern 6: Reply meaning, safest direction on every doubt
Order: **warning -> stop -> meaning** (D-04, D-05). Implementation is token-run matching on `utterance.normalise` output (the same technique `setup._meaning` uses for `later` phrases), over both languages' lists regardless of the call language (patients code-mix).

```python
# app/calls/dose.py (sketch)
from app.rx.utterance import normalise

def _has(spoken: list[str], phrases) -> bool:
    for p in phrases:
        words = normalise(p).split()
        if words and any(spoken[i:i+len(words)] == words for i in range(len(spoken) - len(words) + 1)):
            return True
    return False

def find_warning(text: str, ref) -> str | None:
    spoken = normalise(text or "").split()
    for category, by_lang in ref.warning_words["categories"].items():
        if any(_has(spoken, words) for words in by_lang.values()):
            return category            # category only; the words are never stored or put in an alert
    return None                        # no negation filter on purpose: "no chest pain" still warns (false alarm is the safe error)

def dose_meaning(text: str, ref) -> str:        # "taken" | "not_yet" | "unclear"   (stop is handled before this)
    spoken = normalise(text or "").split()
    if not spoken:
        return "unclear"
    lex = ref.lexicon
    not_yet = [*lex["later"], *(p for lang in ref.intents.values() for p in lang["not_yet"])]
    neg = {t for w in lex["negation"] for t in normalise(w).split()}
    if _has(spoken, not_yet) or neg & set(spoken):    # "no", "nahi li", "not yet", "haven't" -> not yet (a safe, recoverable answer)
        return "not_yet"
    taken = [p for lang in ref.intents.values() for p in lang["taken"]]   # whitelist
    if _only_covered_by(spoken, taken, FILLERS) :     # every token is part of a taken phrase or a courtesy word, >= 1 taken phrase
        return "taken"
    return "unclear"                                  # "haan lekin", "okay wait", "ok", "theek hai", "maybe", noise
```
Rules that matter more than the code:
- **"Taken" is whitelist-only and bare:** every token must be inside a matched taken phrase or in a small courtesy/filler set (`ji, please, thanks, thank, you, already, maine, ne`); at least one real taken phrase. Hedges (`lekin`, `but`, `wait`, `ruko`, `maybe`) are not in the set, so they fall to `unclear`. This is the same direction the CR-01/WR-01 fixer is taking for setup yes/no.
- **`ok`, `okay`, `theek hai`, `sure`, `sahi`, `ji` alone are NOT taken.** They acknowledge the question, they do not answer it. (The lexicon `yes` list contains them; do not reuse `parse(...)` for dose replies.) Put the exact taken list in `data/intents_{en,hi}.json` `taken` (en: taken, i took it, i have taken it, done, yes, yeah, yep; hi: haan, haan ji, ji haan, le li, le liya, kha li, kha liya, plus Devanagari `हाँ`, `हां`, `ले ली`, `ले लिया`, `खा ली`, `खा लिया`, `जी हाँ`).
- A plain negation or any `later` phrase is `not_yet`, never `unclear`: a patient who says "no" has clearly not taken it and a re-call is the right, harmless consequence.
- Stop and `later` together ("call mat karo, baad mein") is `not_yet` (not stop): a permanent stop must not trigger when the patient is asking for later.
- `wants_stop`: token-run match against an extended `intents.stop_calls` (en: stop calling me, stop calling, stop the calls, don't call me, do not call me, no more calls; hi: band karo, call band karo, call mat karo, call mat karna, phone mat karo, फोन मत करो, कॉल बंद करो, बंद करो). No fuzzy matching.
- Extend `warning_words.json` (both languages are required per category by the loader [VERIFIED: app/refdata/loader.py:182-183]): the current Hindi/English lists are thin (e.g. no "trouble breathing", "chest hurts", "swollen", "bleed", "faint", "black out", "saans phoolna", "chhati mein dard", "soojan", "khoon aa raha", "chakkar"). Add common variants, both scripts. `_meta` already says "completed in Phase 3".

### Pattern 7: Shared safety helpers (dose calls, setup-voice, "any call")
`stop_all(conn, ref, patient, reason, now_iso) -> events` = `stop_calls(conn, reason, None, now_iso)` + `add_alert(conn, "stop_calls", alert_stop_calls text, now_iso)`; the caller also `end_call(..., "stopped")` and settles the slot, all in one transaction. `raise_warning(conn, ref, patient, now_iso)` = `add_alert(conn, "warning", ...)`. Both return events (`alert.created`) published after commit. The tick already refuses to ring when `calls_stopped(conn)` is set [VERIFIED: app/calls/orchestrator.py:131 `if calls_stopped(conn) is not None:`], and a flag that cannot be parsed counts as stopped [VERIFIED: app/db/repo.py:128-129].

Hooks needed for "every call":
- `dose-reply`/`dose-voice`: warning -> stop -> meaning (above). A warning reply ends the call as `warning`; the slot is not taken and follows the normal rule (attempt 1 -> its one re-call, attempt 2 -> missed). A warning never records taken (D-04). If the same sentence also holds a stop phrase, do both in one transaction.
- `setup-voice` (chat.py, after transcription, before `apply_text`): run `find_warning` and `wants_stop`. For a warning, return the existing `_voice_note_turn`-style turn (the current question with `dose_warning` in front), write the alert, change no setup state. For stop, end the call with outcome `stopped`, set the flag, alert. Taps cannot carry words, so `setup-reply` needs no hook. Keep this edit small and sequence it after the CR-01/CR-02 fixer commit.
- Test-call `/reply-voice`: leave as is (the test call only exists when no schedule exists, and it stores no transcript); WR-04's kind guard is still required (Pitfall 5).

### Pattern 8: Dashboard (server derives status; JS lays out)
`GET /api/doses/today` (async): 403 without `consent_caregiver_view` (same shape as `/api/calls/recent` [VERIFIED: app/api/calls.py:320-321 `if not patient["consent_caregiver_view"]: raise HTTPException(status_code=403, ...)`]). Compute today's groups with `group_rings(rings_between(specs, meals, day_start_ist, day_end_ist))`, left-join `dose_slots` by `group_key`. Status mapping (strings the UI shows):

| Source | Label |
|--------|-------|
| `taken` | "Confirmed by patient on call" |
| `calling`, `waiting`, or no row and ring is in the future or inside grace | "Pending" (`waiting` can add "re-call at HH:MM") |
| `missed` | "Missed" (patient answered but did not confirm, or a symptom call) |
| `no_response` | "No response" (neither call was picked up) |
| `stopped`, or calls stopped with no row | "Calls stopped" |
| no row, ring is past grace, ring >= schedule start | "Not called" (edge: app was down; recommended honest fifth label, flagged as an assumption) |

Never the word "verified". Groups earlier than the schedule start (a schedule saved at 10:00 must not list the 08:30 breakfast as "no response") are omitted.
`GET /api/alerts`: consent-gated per D-09 (see Open Question 1), returns `recent_alerts(conn, 20)` rows with `kind`, `message`, `created_label`, `acknowledged` flag. `POST /api/alerts/{alert_id}/acknowledge`: `alert_id: int` path type, `UPDATE alerts SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL`, 404 for an unknown id, 200 idempotent for an already acknowledged one, publish `alert.acknowledged`. An acknowledged alert stays listed with "Acknowledged" (D-09).
SSE: add `dose.changed` and `alert.acknowledged` to the bus docstring and have both cards refetch on `dose.changed`, `call.ended`, `calls.reset`, `clock.changed`, `alert.created`, `alert.acknowledged` (`sse.js` binds any type lazily). Reuse the existing toast for the simulated caregiver notification; publish `alert.created` with `{id, kind, message}`. All DOM via `createElement`/`textContent` (existing test pins forbid `innerHTML`).

### Pattern 9: Time travel lands on "the next thing that happens" (D-07)
`next_event_after(conn, now)` must return the earliest of: (a) the next engine ring group after `now`; (b) a `waiting` slot's `recall_at`; (c) the timeout of a currently `ringing` dose call (`created_at + RING_TIMEOUT + 1 s`) or `active` one (`answered_at + ACTIVE_TIMEOUT + 1 s`); falling back to `next_meal_slot` when no schedule exists (current behaviour). Without (c), pressing **Next slot** while a dose call is still ringing jumps hours ahead before `expire_ringing` has ended it, the new `recall_at` lands far in the past and `settle()` correctly refuses to ring it late, so the demo shows a missed slot after one call. Return a `Slot(label, at)` so `demo.py` (`slot.label.capitalize()`, `slot.at`) is unchanged; label e.g. "After breakfast" or "Re-call".
`demo.py` `reset_demo` must also `DELETE FROM dose_slots` and `DELETE FROM app_state WHERE key='missed_incident'` (calls/call_turns/setup_calls are deleted already; `dose_slots` has no FK so it will not cascade) and keep the profile and saved medicines.

### Pattern 10: phone.js generalisation without breaking pinned strings
`tests/test_pages.py` pins literal strings in `phone.js` and slices the source between `async function renderActiveSetup` and `async function onSetupReply` [VERIFIED: tests/test_pages.py:148-157]. Required pins: `/setup-reply`, `"/setup-voice"` (with quotes), `expected_version: turn.version`, `option_id: option.id`, `Nadi is calling to set up your medicines`, `wireMic(call, mic, countdown, card, lines, replies, setupVoice(turn))`, `mic.disabled = true; // half-duplex`, `mic.disabled = false`, `canRecord()`, no `innerHTML`, `String(turn.version)`, `voice.send(call,`. So: keep those function names, order and strings; add the dose paths beside them (e.g. a `REPLY_PATH = { setup: "/setup-reply", dose: "/dose-reply" }` and `VOICE_PATH = { setup: "/setup-voice", dose: "/dose-voice" }` map, and make `renderActive` route kind `dose` into the same function with `call.kind`). Also: `finishCall` skips the "Reply received" line only for `call.kind === "setup"`; make it `!== "test"`. `onCallEnded` must ignore the dose outcomes `taken`, `not_yet`, `warning`, `stopped` while the card is `active` (the route publishes `call.ended` over SSE before the HTTP response is rendered; otherwise the card flips to "Call ended" before the closing line shows), exactly as it already does for `["agreed", "refused", "not_now"]`. Ringing title for dose: a generic "Nadi is calling about your medicines…".

### Anti-Patterns to Avoid
- **Persisting anything as an APScheduler job** (contradicts D-06; creates the duplicate-ring-on-restart class of bug).
- **Using the old `ux_calls_slot` for dose rows** (two groups at the same instant collide silently under `INSERT OR IGNORE`, so one group is never called). Use `slot_at NULL` + `ux_calls_dose`.
- **Reusing `utterance.parse(...)` for "taken"**: its `yes` set includes `ok`, `theek`, `sahi`, `ji`, and "negation first" maps "not yet" to `no`.
- **Writing the transcript, the symptom words or the patient's words anywhere** (alerts, `call_turns.text`, logs).
- **Recording "taken" from a tap/voice route without claiming the call transition first** (a double submit would record twice or after the call expired).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Once-only ring | In-memory "already called" set / APScheduler jobs / `time.sleep` | Partial unique index + `INSERT OR IGNORE` + rowcount | Survives restart and time travel; the Phase 1 tick already works this way |
| Dose time maths (-30 / +30 / bedtime, course dates, IST) | New offset code | `engine.rings_between`, `group_rings`, `upcoming`, `ring_at` | Already unit-tested (`tests/test_schedule_engine.py`); the setup call told the patient these exact times |
| Alert storage and stop flag | New tables for alerts | `repo.add_alert`, `recent_alerts`, `stop_calls`, `calls_stopped` | Already honour "unreadable flag = stopped" and the single-transaction rule |
| Slot-filling spoken lines | `str.format`/f-strings with OCR names | `readback.fill` over `data/phrases_*.json` | One-pass fill; raises on slot mismatch (threat T-02-08) |
| Audio for lines | Browser-only TTS | `providers.tts.audio_url` + committed mp3 via `pregen_audio.py` | No-key judges hear committed Bulbul only |
| Event delivery to the dashboard | Polling | `EventBus.publish` after commit + `sse.js` `onEvent` | Existing doorbell pattern |
| Text normalisation (Devanagari digits, "can't" -> "can not") | New regexes | `app.rx.utterance.normalise` (apply to both the utterance and the phrase lists) | Same normalisation on both sides makes token-run matching reliable |
| Voice upload guards | New size/MIME handling | Copy the guard order from `setup_voice` / `reply_voice` (`MAX_BODY_BYTES`, `MAX_AUDIO_BYTES`, `EXT_BY_MIME`) | Already reviewed (T-02.1-15) |

**Key insight:** every hard part (idempotency, time maths, safety flag, audio, SSE) already exists; Phase 3's real work is the small `dose_slots` state machine and keeping every "taken" claim conservative.

## Runtime State Inventory

Not a rename/refactor phase. One note: this phase adds new persisted state to an existing SQLite volume; `CREATE TABLE/INDEX IF NOT EXISTS` in `schema.sql` is applied on every startup by `init_db` [VERIFIED: app/db/connection.py:36-49 `conn.executescript(_SCHEMA_FILE.read_text(encoding="utf-8"))`], so existing volumes pick up `dose_slots` and `ux_calls_dose` with no migration. Existing `calls` rows have `group_id`/`attempt_no` NULL, which the partial index ignores (`WHERE kind = 'dose'`).

## Common Pitfalls

### Pitfall 1: Two groups at the same instant
**What goes wrong:** Dinner-after (dinner 20:30 +30 = 21:00) and bedtime 21:00 (bedtime may be set to 21:00 on the setup call; the profile only requires them to be in order) have the same `at`. Under `UNIQUE(patient_id, kind, slot_at)` + `INSERT OR IGNORE`, the second insert is silently ignored and bedtime is never called.
**How to avoid:** `slot_at = NULL` for dose calls (NULLs are distinct in a SQLite unique index) and key uniqueness on `(group_id, attempt_no)`. Test with two groups at one instant.

### Pitfall 2: A recall lost to time travel
**What goes wrong:** Pressing Next slot while a call still rings jumps past the recall window; `settle()` correctly refuses a late recall, so the slot turns missed after one call.
**How to avoid:** Pattern 9: `next_event_after` includes recall times and the ringing/active call timeouts. Test: ring, Next slot (expect +31 s, not the next meal), Next slot (expect `recall_at + 1 s`, a second ring).

### Pitfall 3: `call.ended` arrives before the closing line is rendered
**What goes wrong:** `phone.js` replaces the active card with "Call ended" and the patient never sees/hears "Thank you."
**How to avoid:** Pattern 10 skip list for dose outcomes (same trick as the setup call).

### Pitfall 4: A false "taken" or a false "stop"
**What goes wrong:** Hedged replies recorded as taken make the caregiver think a dose was taken. A false stop is permanent (`calls_stopped` has no resume path in the product; only `/api/demo/reset` clears it [VERIFIED: app/api/demo.py:80]).
**How to avoid:** Whitelist-only bare "taken"; exact-phrase stop; stop+later is not stop (Pattern 6). Document the no-resume limitation (Open Question 3).

### Pitfall 5: Test-call routes can end a dose call
**What goes wrong:** `/api/calls/{id}/reply` and `/reply-voice` do not check `kind` (review WR-04, still open). `{"type":"choice","value":"OK"}` on an active dose call ends it as `replied` and plays the test goodbye. With dose calls now real, `settle()` would treat it as "not taken", but the patient hears the wrong line.
**How to avoid:** Add `if row["kind"] != "test": raise HTTPException(409, ...)` to both routes (reuse `orchestrator.TEST_KIND`), and kind guards in `dose-reply`/`dose-voice` (409 unless `kind == 'dose'`). Test both directions.

### Pitfall 6: Writers running in the thread pool
**What goes wrong:** A plain `def` route that writes can interleave with the async tick.
**How to avoid:** `async def` for all new writing routes; transitions are guarded by `UPDATE ... WHERE status IN (...)` rowcount regardless.

### Pitfall 7: No audio for the filled dose lines in demo mode
**What goes wrong:** The dose line contains brand names and counts, so `CommittedAudioTTS` finds no committed mp3 for it and the judge hears the browser voice (or nothing, with no Hindi voice installed).
**How to avoid:** Add `dose_call_lines(data_dir, lang)` to `app/rx/demo_walk.py` (walk each sample to the summary exactly as `setup_call_lines` does, build rows with `finalise_rows`, derive groups with the engine, build the line with **the same function the runtime uses**) and add it to `pregen_audio.demo_phrases`. The text must be byte-identical (name = `matched_brand or brand`, same count wording, same `{when}`), or the mp3 key will not match. Add an asset test that skips until pregenerated, like `test_every_setup_call_line_has_a_committed_mp3_once_pregenerated`. The developer runs pregen at the last plan's checkpoint (needs their key; the executor must not).

### Pitfall 8: Ringing a group from before the schedule existed
**What goes wrong:** A schedule saved at 08:35 makes the engine yield the 08:30 breakfast group (its meal day is today); the tick would ring the patient seconds after the setup call ended. The Today card would also list earlier groups as "no response".
**How to avoid:** Only ring/list groups with `ring_at >= schedule_start`, where `schedule_start` is the earliest `created_at` among active medicines (stored as `now_iso` at `finalise` [VERIFIED: app/rx/store.py:213-239 `created_at` bound to `now_iso`]).

### Pitfall 9: Meal times saved after the schedule (WR-09)
**What goes wrong:** On the Yes path the schedule commits first and the `patients` meal-time update commits in a second transaction. If the second part fails, dose rings are computed from the old profile meal times while the patient was told the new plan.
**How to avoid:** Ideally fix WR-09 (do the `patients` update in the same transaction as `finalise`); at minimum add a test that after a successful setup `patients.*` equals the told times, since `meals` for the engine come from `patients` (`app/api/schedule.py` and the tick read `patient[key]`). Treat as optional hardening that must not collide with the CR-02 fixer.

### Pitfall 10: Stale wording that mentions only the setup call
**What goes wrong:** After a stop on a dose call, `demo.py` `CALLS_STOPPED_HINT` ("Calls are stopped: the patient said no on the setup call."), the dashboard text ("Calls are stopped. Nadi will not place any call until the demo is reset.") and `chat_calls_stopped` ("said no on the setup call") are inaccurate.
**How to avoid:** Make the hint generic ("the patient asked Nadi to stop calling") and branch on the stored `reason` (`setup_refused` vs `patient_stop`). Honesty rule: UI claims must match behaviour.

### Pitfall 11: Alert flood and double alerts
**What goes wrong:** A third consecutive miss, a re-run of `settle()` or a restart creates another alert.
**How to avoid:** Alert is created only inside the guarded status transition (rowcount 1) and only when `missed_incident` is not set; only a `taken` clears it. Unit-test: miss, miss (1 alert), miss (still 1), taken, miss, miss (2 alerts total), plus a restart in the middle.

### Pitfall 12: Timestamps and timezones
**What goes wrong:** Mixed ISO formats break the string comparisons `expire_ringing` and the recall check rely on.
**How to avoid:** Store UTC ISO with microseconds everywhere (`_iso`, `isoformat(timespec="microseconds")` of `clock.now()`, which is UTC-aware); `group_key` uses the meal day in IST; display via `format_ist`.

### Pitfall 13: Long dose call timing out mid-conversation (WR-03)
**What goes wrong:** `ACTIVE_TIMEOUT` is measured from answer. A dose call has at most ~4 turns, so 5 min is enough; do not widen it for dose calls in this phase (a stuck call blocks later rings). WR-03 is a setup-call concern only.

## Code Examples

### Placement transaction (tick)
```python
# Source: pattern of app/calls/orchestrator.py tick() + app/api/chat.py place_setup_call()
cur = conn.execute("INSERT OR IGNORE INTO dose_slots (patient_id, group_key, day, meal, phase, ring_at, items_json, status, created_at) "
                   "VALUES (1, ?, ?, ?, ?, ?, ?, 'calling', ?)", (...))
slot_id = conn.execute("SELECT id FROM dose_slots WHERE group_key = ?", (key,)).fetchone()["id"]
cur = conn.execute(
    "INSERT OR IGNORE INTO calls (patient_id, kind, slot_label, slot_at, group_id, attempt_no, language, state, created_at) "
    "VALUES (1, 'dose', ?, NULL, ?, ?, ?, 'ringing', ?)",
    (f"{phase_label}", slot_id, attempt, patient["language"], _iso(now)))
inserted = cur.rowcount == 1
call_id = cur.lastrowid if inserted else None
conn.commit()
# then, only if inserted: await providers.telephony.place_call(call_id=call_id, kind="dose", language=..., slot_label=...)
```

### Answer route branch for kind dose
```python
# Source: pattern of app/api/calls.py answer_call()/phone_state()
turn = (setup_turn(request, conn, row) if row["kind"] == SETUP_KIND
        else dose_store.current_turn(conn, row, _ref(request)) if row["kind"] == "dose"
        else opening_turn(call_id, _ref(request), row["language"]))
# dose current_turn: say[0] = dose_open (attempt 1) or dose_recall_open (attempt 2) from items_json,
# options = [Taken, Not yet] in the call language, version = count of call_turns for the call (0 before the first reply)
```

### Next-event helper (pure, testable)
```python
def next_event(now, ring_ats, recall_ats, call_deadlines):
    """Earliest instant strictly after now among the three sources; None means fall back to the meal slot."""
    later = [t for t in (*ring_ats, *recall_ats, *call_deadlines) if t > now]
    return min(later, default=None)
```

## State of the Art

No ecosystem change applies. One note: Saaras/Bulbul usage is unchanged (reuse `providers.stt.transcribe`, `providers.tts.audio_url`); dose calls add no new provider calls beyond one best-effort TTS prefetch of the opening line in live mode (copy `_prefetch_test_call`; live providers only, failures only cost the browser-voice fallback).

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | The container's `python:3.11-slim` SQLite supports partial indexes (any SQLite >= 3.8.0; image ships a much newer one). The probe ran on host sqlite 3.51.1, not in the image. [ASSUMED] | Data model | If wrong, `init_db` fails at startup; the first task should run the schema in the container (`bash scripts/test.sh`) |
| A2 | Recall is 15 minutes after the first call **ended** (`ended_at`), which for a "not yet" is the reply time. CONTEXT says "15 minutes" without a reference point. [ASSUMED] | Pattern 4 | Off by seconds; low |
| A3 | A warning reply ends the call and the slot then follows the normal re-call rule (so a symptom report can be followed by a "have you taken them?" re-call 15 min later). CONTEXT does not say. [ASSUMED] | Pattern 7, Open Q 2 | Product wording; user should confirm |
| A4 | A plain "no"/"nahi" to "Have you taken them?" is `not_yet` (re-call), not `unclear`. [ASSUMED] | Pattern 6 | If the user wants "no" to count as unclear, tap hints would show earlier; low harm |
| A5 | "ok / okay / theek hai / sure" alone are not "taken" (unclear). CONTEXT lists haan, le li, le liya, yes, done. [ASSUMED] | Pattern 6 | If the user wants "ok" to count, false "taken" risk rises |
| A6 | A fifth, honest status "Not called" for rings that were never placed (app down past grace); the spec lists four labels. [ASSUMED] | Pattern 8 | Cosmetic; could be folded into "No response" |
| A7 | Hindi dose/alert/tap wording and the extra Hindi warning/stop/taken phrases are executor-authored and not native-reviewed. [ASSUMED] | Pattern 1, 6 | Clinical-safety wording errors in Hindi; keep the "not native-reviewed" label |
| A8 | The SSE `call.ended` event can reach the browser before the reply's HTTP response is rendered (inferred from the existing skip list in `onCallEnded`). [ASSUMED from code reading] | Pitfall 3 | If wrong the skip list is harmless |
| A9 | Brand-name pronunciation by Bulbul inside Hindi sentences is acceptable (existing risk from the setup call, unchanged). [ASSUMED] | Pitfall 7 | Audible only; developer listens at the checkpoint |

## Open Questions (RESOLVED)

1. **Does the consent gate on the Alerts card hide warning-symptom and stop alerts when `consent_caregiver_view` is off?** **RESOLVED: see 03-CONTEXT D-P1 (and D-P6).**
   - What we know: D-09 gates the Alerts card by that consent "except that the setup-refusal card stays as 02.1-03 built it" (the Setup call card is ungated, reasoning: the caregiver must be told when the patient says no, 02.1 D-05). SAFE-01 and CALL-11 both say "caregiver alert".
   - What's unclear: whether a symptom or stop alert may be invisible to a caregiver the patient did not give view consent to.
   - Recommendation: follow D-09 literally for `missed_doses` and Today's doses; show `stop_calls` through the already-ungated Setup call card (it already has a "Calls are stopped" notice, make it generic); and **recommend the planner ask the user to also leave `warning` ungated** (patient-safety). Default if unanswered: literal D-09 (everything except setup refusal gated).
2. **Should a warning reply count toward the slot's re-call / miss logic?** Recommended: yes, uniform rule (not taken -> one re-call -> missed), alert is separate. Alternative: no re-call after a symptom. Confirm with the user. **RESOLVED: see 03-CONTEXT D-P2.**
3. **Is there any way to resume calls after "stop calling me"?** Today the only clear is `POST /api/demo/reset`. Recommended for this phase: none (keep it basic) and state it plainly in the README/deck; a "Resume calls" button on the Stop alert is a small follow-up if wanted. **RESOLVED: see 03-CONTEXT D-P3.**
4. **WR-09 (two-transaction Yes path):** fix now (touches the code the CR-02 fixer just changed) or accept and document? Recommended: accept, add the test from Pitfall 9, and note it in the plan's risks. **RESOLVED: see 03-CONTEXT D-P4.**

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Docker (tests run in the app image via `bash scripts/test.sh`) | all tests | yes | 28.1.1 | none needed |
| Python on the host | not used for tests | 3.14.2 (container uses 3.11) | — | run everything through `scripts/test.sh` |
| SQLite partial indexes | `ux_calls_dose` | yes (host probe 3.51.1; image assumed, A1) | — | none; verify in container first |
| Sarvam API key | live STT/TTS | not required to build or test | — | demo mode (NoSTT, committed audio) |
| Developer's Sarvam key | pregen of the dose-line mp3s | developer-only | — | until run, the asset test skips and the phone shows captions + browser voice |

**Missing dependencies with no fallback:** none.
**Missing dependencies with fallback:** committed Bulbul audio for the new lines (developer checkpoint at the last plan).

Quick test commands: `bash scripts/test.sh tests/test_dose_*.py -x -q` (per task), `bash scripts/test.sh -q` (full suite; last recorded 1768 passed, 3 skipped), `bash scripts/smoke.sh`, `bash scripts/fresh_clone_smoke.sh`. (Validation Architecture section omitted: `workflow.nyquist_validation` is `false` in `.planning/config.json`.)

## Security Domain

`security_enforcement` is enabled (`security_asvs_level: 1`).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no (the whole app is unauthenticated demo; Host/Origin guard exists in `app/security.py`) | existing `HostOriginGuard` |
| V3 Session Management | no | — |
| V4 Access Control | yes | `consent_caregiver_view` gate on `/api/doses/today` and `/api/alerts`; reply routes check `kind` and `state` (409) |
| V5 Input Validation | yes | pydantic `extra="forbid"` bodies with `max_length`; closed option set (`taken`/`not_yet`); `alert_id: int`; audio size/MIME guards copied from `setup_voice` |
| V6 Cryptography | no | none added |
| V7/V8 Logging, data protection | yes | transcripts never stored or logged (`call_turns.text` NULL for voice); alert messages carry no patient words or symptom text; photo handling unchanged |
| V13 API | yes | idempotent acknowledge; 404/409/403 semantics as above |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| False "taken" recorded (hedge, noise, background TV saying "yes") | Tampering / Repudiation | Whitelist-only bare "taken", never from silence/unclear; "confirmed by patient on call" wording, never "verified" |
| False stop silently ends all reminders | Denial of Service | Exact phrase list, stop+later is not stop, caregiver alert on every stop, no fuzzy matching |
| Missed warning symptom | Elevation of risk (safety) | Warning check first on every reply, over-trigger on negations, both languages and both scripts, category-only storage |
| Double submit / replay of a reply on an ended call | Tampering | `end_call` claim (`state IN ('active')`), `expected_version`, `ux_turn_seq` IntegrityError -> 409 |
| Reply to the wrong call kind (WR-04) | Tampering | `kind` guards on all five reply routes |
| Alert flood / duplicate alerts | DoS | Guarded transition + `missed_incident` flag |
| XSS via patient/medicine/alert text in the dashboard | Tampering | `textContent` only; existing page tests forbid `innerHTML` |
| PII to an external LLM | Information disclosure | No LLM on dose calls; nothing sent anywhere new |
| Stale audio blob stored | Information disclosure | In memory only, `del audio`, same as `setup_voice` |

## Suggested plan shape (for the planner; small enough for well under a day)

| Plan | Wave | Scope | Requirements |
|------|------|-------|--------------|
| 03-01 | 1 | `dose_slots` + `ux_calls_dose` in `schema.sql`; `app/calls/dose.py` (lines, `find_warning`, `wants_stop`, `dose_meaning`, labels); phrases/intents/warning_words data (en+hi); unit tests (the reply-meaning table is the highest-value test) | CALL-07/10/11, SAFE-01 |
| 03-02 | 2 | `dose_store.py` (`due`, `place`, `settle`, `escalate`, `next_event`), tick dose path (test call retired when a schedule exists), `demo.py` reset + hints; tick/settle/escalation/restart tests (two-group-same-instant, double tick, restart between insert and publish, recall after restart, one alert per incident, time-travel Next slot sequence) | CALL-08, ESC-01/02, INFRA-04, D-06/07 |
| 03-03 | 3 | `app/api/dose.py` routes `dose-reply`/`dose-voice`; `phone_state`/`answer_call` dose branch; stop + warning shared helpers; `setup_voice` hook; WR-04 guards; `phone.js` generalisation + pinned-string tests | CALL-07/10/11, SAFE-01 |
| 03-04 | 3 (parallel with 03-03; disjoint files except `bus` docstring) | `/api/doses/today`, `/api/alerts`, acknowledge; Today's doses + Alerts cards (`dashboard.js`, css), SSE, toast; page pins | DASH-01, DASH-03 |
| 03-05 | 4 | `demo_walk.dose_call_lines`, `pregen_audio` set, asset test (skips until generated), smoke additions (ring, answer, taken, restart, no double ring), README/honesty wording; **checkpoint:** developer runs `bash scripts/probes/run.sh scripts/pregen_audio.py` and commits the mp3s | CALL-07, INFRA-04 |

Do not touch while the concurrent fixer works: `app/calls/setup.py` `_meaning`, `app/rx/utterance.py`, and the Yes-save branch of `app/api/chat.py` `_apply_setup_step`. Phase 3 only needs a small, later insertion in `setup_voice`.

## Sources

### Primary (HIGH confidence): files read this session
- `/Users/yash/WisprFlow Challenge/.planning/phases/03-reminder-calls-alerts/03-CONTEXT.md` (decisions D-01..D-09)
- `.planning/ROADMAP.md` Phase 3 section and `.planning/REQUIREMENTS.md` (CALL-07, CALL-08, CALL-10, CALL-11, ESC-01, ESC-02, SAFE-01, DASH-01, DASH-03, INFRA-04)
- `.planning/phases/02.1-chat-setup/02.1-REVIEW.md`, `02.1-REVIEW-DISPOSITION.md`, `02.1-06-SUMMARY.md`, `02.1-07-SUMMARY.md`
- `app/calls/{orchestrator,slots,turns,bus,setup}.py`, `app/api/{calls,chat,demo,schedule,patient,system}.py`, `app/db/{connection,repo}.py`, `app/db/schema.sql`, `app/main.py`, `app/clock.py`, `app/schedule/engine.py`, `app/rx/{store,readback,utterance,demo_walk}.py`, `app/refdata/loader.py`, `app/providers/{base,demo,registry}.py`, `app/speech.py`
- `app/web/js/{phone,dashboard,upcoming,sse,app}.js`, `app/web/index.html`
- `data/{warning_words,intents_en,intents_hi,lexicon,phrases_en,phrases_hi}.json`
- `tests/test_tick.py`, `tests/test_pages.py` (pins), `tests/test_demo_assets.py`, `tests/conftest.py`; `scripts/test.sh`, `scripts/pregen_audio.py`, `scripts/smoke.sh`
- Local SQLite probe (host sqlite 3.51.1): partial unique index + NULL `slot_at` + `INSERT OR IGNORE` behave as described.

### Secondary / Tertiary
None: no web sources were needed; this phase adds no libraries and no provider behaviour.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH, no changes; everything reused from the repo
- Architecture: HIGH for the data model, tick, settle and idempotency (derived from code read and a local SQLite probe); MEDIUM for exact UI wording and Hindi phrases
- Pitfalls: HIGH for 1, 2, 5, 7, 8, 10 (traced in code); MEDIUM for 3 (SSE ordering inferred)
- Reply-meaning rules: MEDIUM-HIGH; these are product-safety choices flagged in the Assumptions Log

**Research date:** 2026-11-29
**Valid until:** end of the hackathon (code freeze Mon 30 Nov 2 PM IST); the repo is the only moving part
