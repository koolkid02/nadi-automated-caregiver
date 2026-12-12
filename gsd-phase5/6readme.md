# Nadi — GSD next phases (5 & 6)

Spec-driven. The designs are the source of truth. If code and spec disagree, the spec wins; if the spec is wrong, change the spec first, then the code.

**Deadline:** finale 13 Dec 2026. Phase 5 → Phase 6 in order. Each phase must leave `docker compose up` working with **no API keys** (demo mode).

---

## 0. Repo setup for spec-driven work (do once)

```
design/
  screens/Main.dc.html        # Alerts tab
  screens/Medicines.dc.html
  screens/Activity.dc.html
  screens/VisitPrep.dc.html   # Doctor visit summary
  canvas.json
  tokens.md                   # colours, fonts, spacing (below)
.planning/specs/
  ui-spec.md                  # Phase 5 (this doc, section 1)
  calls-graph-spec.md         # Phase 6 (this doc, section 2)
```

Add to `CLAUDE.md`:
> Before changing any UI, open the matching file in `design/screens/` and match its structure, copy and states exactly. Before changing call/agent logic, read `.planning/specs/calls-graph-spec.md`. Never invent fields not in the data contracts.

### Design tokens (`design/tokens.md`)
| Token | Value |
|---|---|
| Fonts | Manrope (headings), Inter (body) |
| Background | `#F6F4EF` |
| Primary (teal) | `#0E6655` |
| Urgent | text `#B42318` on `#FEF3F2` |
| Warning (amber) | text `#93370D` on `#FFFAEB` |
| Info (indigo) | `#3E4C9A` |
| Min tap target | 44px |
| Frame width | 390px (mobile-first) |

---

## PHASE 5 — Caregiver app, built exactly from the designs

**Goal:** the 3-tab app + Doctor visit summary, every card driven by backend data (no hard-coded demo text in HTML).

### 5.0 Replace the old alert system (do first)
The Round 2 alert code was a flat list (missed dose → alert). The new system is typed and owned by tabs. Migrate, don't bolt on.

| Old (Round 2) | New |
|---|---|
| One generic alert type, text only | `type` + `severity` + `status` (see 5.2) |
| Alerts created inline wherever an event happened | One `alerts/service.py: create_alert()` — the only place alerts are written; rules/graph call it |
| No caregiver action | `POST /api/alerts/{id}/action` → handled / approve / skip, stored |
| All alerts on one page | Routed by type: urgent, missed_meal, missed_dose, pattern, refill → **Alerts**; refill_request (patient asked) → **Medicines** |
| Alert on any missed activity | Activity alerts **only for missed meals**; walk/water just logged |
| No patient quote | `quote` + `quote_lang` + English translation from the call |
| No dedup | Dedup key = (patient, type, medicine/meal, date): one open alert, update count instead of new card |
| No escalation | Missed dose: call patient → no answer after 15 min → retry once → alert caregiver (P0). Urgent bypasses everything |
| — | Pattern alert (e.g. night dose missed 3 of last 7 days) built from `dose_events` |

Steps:
1. `/gsd:map-codebase` → list every place the old code creates/reads alerts.
2. New `alerts` table + migration script that converts old rows (type=`missed_dose`, severity=`warning`, status=`handled` if old ones were marked done).
3. Swap all writers to `create_alert()`; delete the old alert functions and old alert page.
4. Tests: dedup, routing by tab, meal-only activity alerts, escalation timing, urgent bypass.

Acceptance: `grep` finds no alert inserts outside `alerts/service.py`; old alert page route removed.

### 5.1 Screens → routes
| Screen | Route | Design file |
|---|---|---|
| Alerts | `/` | `Main.dc.html` |
| Medicines | `/medicines` | `Medicines.dc.html` |
| Activity | `/activity` | `Activity.dc.html` |
| Doctor visit summary | `/visit-prep` | `VisitPrep.dc.html` |

Bottom nav on Alerts/Medicines/Activity. Visit prep opens from the "Prepare for doctor visit" button on Activity, has a back link.

### 5.2 Data contracts (SQLite tables → API)
```
alerts(id, patient_id, type, severity, title, body, quote, quote_lang,
       created_at, status)            # type: urgent|missed_meal|missed_dose|refill|refill_request|pattern
                                      # severity: urgent|warning|info ; status: open|handled|approved|skipped
medicines(id, patient_id, name, strength, timing, food_rule, stock_left,
          daily_qty, source_rx_id, confirmed_by_voice BOOL)
dose_events(id, medicine_id, scheduled_at, status, call_id)   # taken|missed|pending
activity_events(id, patient_id, kind, value, said_quote, call_id, at)  # kind: meal|walk|water|feeling
call_events(id, patient_id, call_id, intent, quote, at)       # every intent the graph extracts
orders(id, patient_id, medicine_id, qty, mode, status, partner, amount, created_at) # mode: auto|approval ; partner always DEMO for finale
prescriptions(id, patient_id, doctor, date, image_path, status)
```

### 5.3 API
```
GET  /api/alerts?patient_id=           -> open + today's handled
POST /api/alerts/{id}/action {action}  -> handled|approve|skip
GET  /api/medicines?patient_id=
POST /api/prescriptions (photo)        -> OCR draft -> voice confirm flow
GET  /api/activity?patient_id=&date=
GET  /api/visit-summary?patient_id=&since=
```

### 5.4 Acceptance criteria (verify against the design file, side by side)
- [ ] Alerts: urgent card sits on top; missed meal shows the patient's own words + translation; refill "Approve" → "Order placed · DEMO ORDER".
- [ ] Patient says "need to order medicines" on a call → `call_events.intent=order_request` → `refill_request` alert appears on **Medicines** tab with the quote and "ran out" reason. (Stored in backend, read by frontend — never hard-coded.)
- [ ] Medicines: stock bar, "Refill soon" at ≤7 days, "Out of stock" at 0.
- [ ] Activity: 6 tiles; alert only for **missed meal** (not walk/water).
- [ ] Visit summary sections in this order: How she said she felt (counts, "not a diagnosis") → medicines taken → meals & activity → family questions → prescriptions → "Doctor reports — coming later" (out of scope, dashed placeholder).
- [ ] Every price shows as a placeholder or DEMO; no real partner name implied as live.
- [ ] Copy rule: Nadi never diagnoses. Grep UI strings for "diagnos", "you have" — only allowed in the disclaimer.

---

## PHASE 6 — Calls rebuilt on LangGraph

**Goal:** replace the hand-written call logic with a LangGraph graph. Scope = **call flow + proactive agent loop only**. FastAPI, SQLite, scheduler, Docker stay.

### 6.1 Why LangGraph here
- A call is a state machine with branches → graph nodes/edges.
- Caregiver approval = `interrupt()` (human-in-the-loop), resumed when the caregiver taps Approve.
- `SqliteSaver` checkpointer → a call/approval survives restarts; same SQLite volume.
- LLM is used only where needed (intent + extraction); rules stay deterministic.

### 6.2 Graph 1 — `call_graph` (one patient call)
State:
```python
class CallState(TypedDict):
    patient_id: str; call_id: str; purpose: str  # dose_check|meal_check|refill|checkin|inbound
    lang: str; turns: list[dict]                  # {speaker, text, text_en}
    intents: list[str]; extracted: dict           # meds_taken, meal, walk, feeling, order_items
    stop_requested: bool; urgent: bool; done: bool
```
Nodes:
```
greet            -> says it is Nadi, an automated assistant (never a doctor's/family voice)
listen           -> STT (Sarvam) or demo transcript
understand       -> LLM: intent + slots (JSON schema, strict). Intents:
                    took_dose | missed_dose | ate | skipped_meal | walked | feeling
                    | order_request | stop | urgent_symptom | other
safety_check     -> deterministic: urgent keywords (chest pain/"nenju vali", fall, breathless)
                    -> urgent=True, skip to close + urgent alert
respond          -> next question or confirmation (TTS Bulbul / demo text)
confirm_order    -> read back ONLY prescribed meds + qty; needs explicit "yes"
close            -> goodbye; write call_events, dose/activity events, alerts
```
Edges: `greet→listen→understand→safety_check→(urgent? close : respond)→listen…`; `order_request→confirm_order→close`; `stop→close` (and set stop flag in guardrails); max 6 turns then close.

### 6.3 Graph 2 — `agent_loop` (proactive, run by APScheduler every 5 min)
```
triggers   -> due doses, missed doses, low stock, no-meal-reported, patterns
rules      -> deterministic decision table (P0 missed dose escalation, P0 refill, P1 pattern)
guardrails -> quiet hours 22:00–07:00; ≤4 patient calls/day; ≤2 caregiver pings/day;
              stop honoured; urgent bypasses all
act        -> start call_graph | create alert | create order
approval   -> interrupt() for orders outside family rules; resume on POST /api/alerts/{id}/action
memory     -> write outcome
```
Order modes: **auto** within family rules (budget, max qty, approved partner) else **approval**. Fixed guardrails: prescription meds only, never Schedule X, qty cap, caregiver always notified, all logged. Partner + payment = `MockPartner`, labelled DEMO.

### 6.4 Code layout
```
app/graphs/call_graph.py
app/graphs/agent_loop.py
app/graphs/state.py
app/graphs/nodes/{greet,listen,understand,safety,respond,confirm_order,close}.py
app/llm/sarvam_chat.py     # thin LangChain-compatible wrapper; DemoLLM when no key
app/adapters/pharmacy.py   # PharmacyAdapter: place_order, order_status ; MockPartner
```

### 6.5 Acceptance criteria
- [ ] `docker compose up` with no keys: demo call runs end-to-end on scripted transcripts (DemoLLM + text TTS).
- [ ] Unit test per intent: transcript in → expected intent + DB rows out (include Tamil/English code-mix lines from the designs: "illa, pasikkala", "Maathirai theernthu pochu, order pannanum", "nenju vali").
- [ ] "nenju vali" → urgent alert on Alerts tab within the same call, no further questions asked.
- [ ] "order pannanum" → read-back of prescribed meds only → yes → order (auto or approval per rules) → Medicines tab alert.
- [ ] Approval interrupt survives a container restart (checkpointer).
- [ ] Guardrail tests: no calls 22:00–07:00 (except urgent); 5th call of the day blocked; "stop" ends calls.
- [ ] Graph diagram exported (`graph.get_graph().draw_mermaid()`) into `docs/` — use it in the deck.

---

## GSD commands
```
/gsd:new-milestone "Finale: spec-driven UI + LangGraph calls"   (or add phases 5–6 to roadmap)
/gsd:plan-phase 5 --skip-research
/gsd:execute-phase 5
/gsd:verify-work 5        # compare each screen with design/screens/*.dc.html
/gsd:plan-phase 6
/gsd:execute-phase 6
/gsd:verify-work 6
```
Cut line if time runs out: ship Phase 5 fully + Phase 6 `call_graph` only (agent_loop stays on the old scheduler code).