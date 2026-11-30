# Nadi eval results
mode: no-key (deterministic checks only; live sections not run)
date: 2026-11-30 11:22 IST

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

not run: needs --live and a key. 19 labelled utterances are ready in data/eval/fallback_utterances.json; the deterministic parser scores 0 on them by construction.

## EVAL-03 schedule tests

tests/test_schedule_engine.py + tests/test_patterns.py: passed 315, failed 0, 0.2 s

## EVAL-03 drug matcher negative set

What this measures: BrandMatcher against drugs.csv. A name that is not on the list must never be matched to a medicine, and every sound-alike pair must be reported from both sides so Nadi always confirms it.
brands not on the list: 15/15 come back tier none with no candidate
generic names: 6/6 come back tier none with no candidate
misspelling never matched exactly (Dulo 650): 1/1
sound-alike pairs in data/sound_alike.csv reported from both sides: 16/16 (8 pairs)
tests/test_matcher.py: passed 104, failed 0, 0.1 s

## EVAL-04 latency (live path)

not run: needs --live and a key.
