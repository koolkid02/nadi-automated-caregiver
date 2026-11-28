---
status: testing
phase: 02-setup-flow
source: [02-VERIFICATION.md]
started: 2026-11-28T13:45:47Z
updated: 2026-11-28T13:45:47Z
---

## Current Test

number: 1
name: Browser click-through at laptop width and 375 px (3 samples → summary → confirm → Dashboard)
expected: |
  Cards show every field with its word; one question at a time; summary grouped per meal slot with the hand-written label; after Confirm the photo panel is gone and the Dashboard lists upcoming doses; nothing overflows at 375 px.
awaiting: user response

## Tests

### 1. Browser click-through at laptop width and 375 px (3 samples → summary → confirm → Dashboard)
expected: Cards show every field with its word; one question at a time; summary grouped per meal slot with the hand-written label; after Confirm the photo panel is gone and the Dashboard lists upcoming doses; nothing overflows at 375 px.
result: [pending]

### 2. Make the 3 sample photos and start each sample
expected: The photo appears beside the read-back (CONF-01) and the fixtures still match what is printed on it.
result: [pending]

### 3. Live photo upload and Document AI probe with a real key (RX-01/RX-02, D-12)
expected: Job completes inside 90 s; live shape read into all fields with per-field confidence; an unknown shape makes Nadi ask, never guess; a total miss offers Retake or Type the medicines.
result: [pending]

### 4. Real mic + Saaras on laptop Chrome and phones (VOICE-02, VOICE-03)
expected: Stops at 15 s; transcript handled like typed input; brand names stay Latin script; heard text shown; without a key Nadi says voice is unavailable and changes nothing.
result: [pending]

### 5. Live sarvam-105b fallback with scrubbed text (SAFE-02 live)
expected: Only scrubbed text is sent; answer validated against the closed schema; invalid/unavailable answer gives "not caught" with no state change.
result: [pending]

### 6. Listening verdict on the 6 Hindi clips and the 10 new lines
expected: Clear, calm, well-paced; any mangled brand recorded.
result: [pending]

### 7. Native-speaker read of Hindi/Hinglish phrases, lexicon and English negation vocabulary
expected: Natural, safe wording; negations ("theek nahi hai", "mat hatao", "don't remove") behave as expected.
result: [pending]

### 8. Physical/pharmacist check of the 6 unverified drug rows and the corrected Met XL 25
expected: Ingredients and strengths match the real product; anything uncertain removed or labelled.
result: [pending]

### 9. Decide: hand-written fixture confidences shown as high/medium/low (review IN-02)
expected: A judge looking only at a card does not mistake invented numbers for Sarvam's scores.
result: [pending]

### 10. Say or type "5 days" at "What should I change?"
expected: Not read as the fifth option (Food); sets the duration or is "not caught".
result: [pending]

## Summary

total: 10
passed: 0
issues: 0
pending: 10
skipped: 0
blocked: 0

## Gaps
