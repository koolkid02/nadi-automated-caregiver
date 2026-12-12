# Phase 1 — Day-1 live probe results

## Decisions

Status on 2026-11-28: the Bulbul probe is done. The Document AI and Saaras probes were skipped by the developer to run later, so they are PENDING. Nothing below is guessed.

| Probe | Decision | Evidence |
|-------|----------|----------|
| Document AI extract on the 3 samples | PENDING — not run yet | Sample photos not made yet (data/samples/raw/ is empty), so no fixtures were recorded. See the probe:docai block. |
| Saaras on Chrome desktop | PENDING — not run yet | No recordings in the nadi-data volume. See the probe:stt block. |
| Saaras on Android Chrome | PENDING — not run yet | Same. Needs the HTTPS tunnel. |
| Saaras on iPhone Safari | PENDING — not run yet | Same. Needs the HTTPS tunnel. If it fails, FALLBACK = client-side 16 kHz WAV encoding in Phase 2. |
| Bulbul English and Hindi | GO: bulbul:v3, en priya, hi ritu, pace 0.9 | probe:tts: all 12 clips ok (latency 693-1839 ms). Developer listened and chose the speakers. probe:voice: pinned, 4 committed mp3s. |

## Build

- First clean build: 57 s (`docker compose build`, python:3.11-slim already pulled), from 01-01-SUMMARY.
- Image size: 720 MB when measured in plan 01-01 (pip layer 404 MB); `docker image ls` shows 721 MB after plan 01-07.

<!-- probe:docai:start -->
## Document AI (Sarvam Vision) on the 3 sample prescriptions

Not run (skipped by user, to run later). The three sample photos have not been made yet, so no fixture was recorded and there is no GO or FALLBACK decision.

To run it: make data/samples/raw/{printed,neat,messy}.jpg, then
`bash scripts/probes/run.sh scripts/prepare_samples.py` and `bash scripts/probes/run.sh scripts/probes/probe_docai.py`.
This block is replaced by the probe's own output.
<!-- probe:docai:end -->

<!-- probe:voice:start -->
## Pinned voice and committed demo audio

- Model: bulbul:v3
- Pace: 0.9
- Speakers: en priya, hi ritu
- Pinned: yes (at 2026-12-12T18:10:27.386708+00:00)
- Files generated: 171, already present (skipped): 343, failed: 0

Run at 2026-12-12T18:10:27.386708+00:00. Commit data/audio/ so no-key judges hear Bulbul.
<!-- probe:voice:end -->

<!-- probe:tts:start -->
## Bulbul speaker audition (en-IN and hi-IN)

Model bulbul:v3, pace 0.9. Text 1 is the test-call line, text 2 the brand sentence.

| Language | Speaker | Text | Status | Latency ms | Bytes | File |
|----------|---------|------|--------|-----------|-------|------|
| en-IN | priya | 1 (test call) | ok | 1108 | 56842 | en_priya_1.mp3 |
| en-IN | priya | 2 (brand sentence) | ok | 1408 | 112849 | en_priya_2.mp3 |
| en-IN | kavitha | 1 (test call) | ok | 768 | 50573 | en_kavitha_1.mp3 |
| en-IN | kavitha | 2 (brand sentence) | ok | 1771 | 131239 | en_kavitha_2.mp3 |
| en-IN | shubh | 1 (test call) | ok | 693 | 49319 | en_shubh_1.mp3 |
| en-IN | shubh | 2 (brand sentence) | ok | 1112 | 87353 | en_shubh_2.mp3 |
| hi-IN | ritu | 1 (test call) | ok | 723 | 53916 | hi_ritu_1.mp3 |
| hi-IN | ritu | 2 (brand sentence) | ok | 1739 | 117446 | hi_ritu_2.mp3 |
| hi-IN | kavitha | 1 (test call) | ok | 847 | 64365 | hi_kavitha_1.mp3 |
| hi-IN | kavitha | 2 (brand sentence) | ok | 1834 | 143360 | hi_kavitha_2.mp3 |
| hi-IN | shubh | 1 (test call) | ok | 814 | 55170 | hi_shubh_1.mp3 |
| hi-IN | shubh | 2 (brand sentence) | ok | 1838 | 123715 | hi_shubh_2.mp3 |

Next: listen to the files in scripts/probes/out/tts/, then run bash scripts/probes/run.sh scripts/pregen_audio.py --speaker-en NAME --speaker-hi NAME

Run at 2026-11-27T23:51:44.280397+00:00.
<!-- probe:tts:end -->

<!-- probe:stt:start -->
## Saaras speech-to-text from browser recordings

- Chrome desktop: not run (skipped by user, to run later)
- Android Chrome: not run (skipped by user, to run later)
- iPhone Safari: not run (skipped by user, to run later)

No recordings are logged yet, so there is no GO or FALLBACK decision.
To run it: start the app with NADI_ENABLE_PROBE=true, open /probe in each browser (Android and iPhone need an HTTPS tunnel), record two English and two Hindi tries, then run bash scripts/probes/run.sh scripts/probes/report_stt.py.

Run at 2026-11-27T23:57:50.517774+00:00.
<!-- probe:stt:end -->
