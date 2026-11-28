# Phase 2: Setup Flow - Discussion Log

**Date:** 2026-11-28
**Mode:** default (interactive, over Remote Control)
**Areas selected:** Read-back pacing, Dose timing rules, Live photo fallback, Unclear answers (all four)

## Read-back pacing
| Question | Options | Selected |
|---|---|---|
| How Nadi reads each medicine | One sentence then ask / Field by field | One sentence then ask |
| Screen while reading | Full list, current highlighted / One card at a time | Full list, current highlighted |
| After "correct / haan" | Auto-advance / Wait for Next tap | Auto-advance |
| Add/delete medicines | Both / Delete only / Neither | Both |

## Dose timing rules
| Question | Options | Selected |
|---|---|---|
| Before-food offset | 30 min before / 15 min before / At meal | 30 min before |
| Frequency mapping | Standard (OD=breakfast) / OD=dinner | Standard |
| Food-independent timing | With after-food call / At meal time | With after-food call |
| Mid-day confirm start | Next slot today / Tomorrow / Ask | Next slot today |

## Live photo fallback
| Question | Options | Selected |
|---|---|---|
| Vision failure | Retry then type / Vision LLM fallback / Error + samples | Retry once, then type |
| Waiting UX | Progress + Nadi speaks / Spinner | Progress + Nadi speaks |
| Demo upload | Explain + offer samples / Hide upload | Explain + offer samples |

## Unclear answers
| Question | Options | Selected |
|---|---|---|
| Unmatched answer | Sarvam LLM then re-ask / Re-ask then taps / Straight to taps | Sarvam LLM, then re-ask |
| Hinglish coverage | Core set both scripts / English + yes/no Hindi | Core set, both scripts |
| Risky edit check | Read back + confirm / Extra warning | Read back + confirm |

## Claude's discretion
State machine design, doubtful-field thresholds, Hindi caution wording, SOS explanation wording, summary/dashboard presentation, whether Reset keeps the prescription, photo deletion mechanics.

## Deferred
General vision LLM fallback; extra warning for strength/dose edits.
