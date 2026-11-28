# API Coverage — Sarvam AI (api.sarvam.ai)

> Full coverage by default. Opt-outs are explicit, reasoned decisions.
> Phase 2 integrates Sarvam through the existing provider adapters (app/providers/sarvam/*), chosen only in build_providers.

| capability | decision | reason |
|---|---|---|
| doc-ai extract (submit, status, results) | INTEGRATE | |
| doc-ai parse | OPT-OUT | not needed yet: parse plus LLM structuring gives LLM-guessed confidences; extract is the primary path (STACK.md) |
| doc-ai split | OPT-OUT | not needed: prescriptions are single-page photos |
| doc-ai classify | OPT-OUT | not needed: every upload is a prescription by construction |
| speech-to-text REST (saaras:v4, codemix, keyterms) | INTEGRATE | |
| speech-to-text-translate | OPT-OUT | not needed: Nadi parses the caregiver's own words, a translation would lose brand names |
| speech-to-text realtime websocket | OPT-OUT | not needed: answers are at most 15 s, REST is adequate (STACK.md) |
| speech-to-text batch | OPT-OUT | not needed: no long recordings |
| text-to-speech REST (bulbul:v3) | INTEGRATE | |
| text-to-speech streaming | OPT-OUT | not needed yet: lines are short and cached or pre-generated |
| text-to-speech pronunciation dictionary (dict_id) | OPT-OUT | not needed yet: only if the Hindi audition finds a mangled brand (plan 02-09 records it) |
| chat completions v1 (sarvam-105b, json_schema) | INTEGRATE | |
| chat completions with sarvam-105b-conversations | OPT-OUT | not needed yet: json_schema support on it is unconfirmed (STACK.md open question) |
| chat completions v2 (beta) | OPT-OUT | explicitly out of scope: beta line, stay on v1 |
| translate | OPT-OUT | not needed: every spoken line is a fixed bilingual template |
| transliterate | OPT-OUT | not needed: codemix STT keeps brand names in Latin script |
| language identification | OPT-OUT | not needed: the read-back language comes from the profile or the caregiver's switch |
| voice agents / Samvaad instant outbound | OPT-OUT | explicitly out of scope: real telephony is v2 (TEL-01); the simulated browser phone is the demo |
