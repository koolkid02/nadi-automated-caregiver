---
status: testing
phase: 03-reminder-calls-alerts
source: [03-VERIFICATION.md]
started: 2026-11-29T20:00:50Z
updated: 2026-11-29T20:00:50Z
---

## Tests

### 1. Dose call walkthrough with no key (SARVAM_API_KEY= docker compose up --build; /setup at laptop width and 375 px): ring, Answer, meal question, Eaten, Skip, medicine line, Taken
expected: Today's doses shows 'Confirmed by patient on call'. A before-food call, Not yet, the 15-min re-call and the 30-min call-back behave. Two missed groups give Missed / No response, one toast, and an Alerts card with Acknowledge.
result: [pending]

### 2. Restart on the developer's own volume
expected: Today's doses is unchanged and the pending re-call rings exactly once
result: [pending]

### 3. Hindi dose lines and brand-name pronunciation listen
expected: The pinned Bulbul Hindi lines sound right and brand names are acceptable (Hindi is labelled not native-reviewed)
result: [pending]

### 4. Real-microphone voice (hold-to-talk and hands-free) on a dose call
expected: Spoken taken / not yet / stop / warning are heard and handled; no transcript is stored
result: [pending]

## Summary

total: 4
passed: 0
issues: 0
pending: 4
skipped: 0
blocked: 0

## Gaps
