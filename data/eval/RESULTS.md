# Nadi eval results
mode: live
date: 2026-11-30 11:56 IST

## EVAL-01 extraction accuracy before and after confirmation

Source: hand-written fixtures (data/samples/fixtures), not Sarvam Document AI output. This measures the confirmation pipeline on author-written inputs, not the vision model.
What this measures: each field of each medicine, read against the written truth in data/eval/extraction_truth.json (written from data/samples/SAMPLE_SCRIPTS.md, not from the fixtures).
After confirmation: a simulated caregiver answers every question Nadi asks with the paper's value by tap, which stands for a correct spoken answer. The speech step itself is not measured here.

| field | before | after |
|-------|--------|-------|
| brand | 8/9 (89%) | 9/9 (100%) |
| strength | 7/7 (100%) | 7/7 (100%) |
| form | 9/9 (100%) | 9/9 (100%) |
| dose_count | 9/9 (100%) | 9/9 (100%) |
| pattern | 9/9 (100%) | 9/9 (100%) |
| food | 7/7 (100%) | 7/7 (100%) |
| duration_days | 7/7 (100%) | 7/7 (100%) |
| overall | 56/57 (98%) | 57/57 (100%) |

questions asked per sample: printed 2, neat 3, messy 7
wrong and never asked (silent errors): 0
truth not offered as an option: 2: neat m3 duration_days, messy m2 strength
not written on the paper: 6 fields; a value was extracted anyway: 1; a value is still shown after confirmation: 3: printed m3 strength, neat m3 duration_days, messy m2 strength

## EVAL-02 intents (deterministic)

What this measures: the deterministic phrase parser (no model, no network) on data/eval/setup_utterances.json, the same file tests/test_utterance_eval.py scores.
n=231 en=105 hi=126 safety=68 (the requirement's 30 utterances is a floor; the real n is printed)
accuracy overall=1.000 en=1.000 hi=1.000 safety=1.000 (floors: overall 0.90, safety 1.00)
misses: 0
Honesty: the set was written by the parser's author, the labels were written before the parser ran, the Hindi is not native-reviewed, and 100% on it is a regression guard and not an accuracy claim.

## EVAL-02 intents (LLM fallback)

What this measures: the Sarvam-105B fallback (through the PII scrubber) on data/eval/fallback_utterances.json, utterances the deterministic parser does not understand. The set is author-written, the Hindi is not native-reviewed, and the labels were written before any run.
n=19 correct=13 wrong=2 not understood=4 invented=0 call failed=0
invented = a proposal where the right reading is unclear; wrong = a proposal that differs from the label.
A proposal is only ever applied as a pending edit that the caregiver must confirm; the reducer recheck and the read-back are covered by tests/test_llm_fallback.py, not re-run here.
  not understood f01 'break the tablet in two and give one piece'
  wrong f03 'leave out the midday one' -> Parsed(intent='set_slots', field='slots', value=('breakfast', 'dinner', 'bedtime'), option_id=None, source='llm') expected {'intent': 'remove_slot', 'field': 'slots', 'value': ['lunch']}
  wrong f04 'he gets one with his lunch too' -> Parsed(intent='set_slots', field='slots', value=('lunch',), option_id=None, source='llm') expected {'intent': 'add_slot', 'field': 'slots', 'value': ['lunch']}
  not understood f14 'hafte bhar ki dawai hai'
  not understood f16 'गोली के दो टुकड़े करके एक टुकड़ा देना'
  not understood f19 'पखवाड़ा भर दवा देनी है'

## EVAL-03 schedule tests

tests/test_schedule_engine.py + tests/test_patterns.py: passed 315, failed 0, 0.3 s

## EVAL-03 drug matcher negative set

What this measures: BrandMatcher against drugs.csv. A name that is not on the list must never be matched to a medicine, and every sound-alike pair must be reported from both sides so Nadi always confirms it.
brands not on the list: 15/15 come back tier none with no candidate
generic names: 6/6 come back tier none with no candidate
misspelling never matched exactly (Dulo 650): 1/1
sound-alike pairs in data/sound_alike.csv reported from both sides: 16/16 (8 pairs)
tests/test_matcher.py: passed 104, failed 0, 0.1 s

## EVAL-04 latency (live path)

What this measures: wall-clock time of one call per stage on the live path, one after another from this machine (the Sarvam network is included). p50 and p95 are over successful calls (nearest rank); with n under 20, p95 is the slowest call. STT is timed on committed Bulbul clips from data/audio: synthetic speech, not a human voice, so the latency is real but says nothing about recognition accuracy.

| stage | n | ok | failed | p50 ms | p95 ms |
|-------|---|----|--------|--------|--------|
| vision | 0 | 0 | 0 | - | - |
| stt | 10 | 10 | 0 | 344 | 1045 |
| llm | 19 | 19 | 0 | 474 | 777 |
| tts | 6 | 6 | 0 | 426 | 557 |
vision: not measured: no sample photos on this machine (data/samples/<id>.jpg)
