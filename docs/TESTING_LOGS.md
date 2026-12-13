# Test logs for live testing

**Developer only.** The trace holds what the patient said. Never turn it on in a real deployment, never commit the file.

## Turn it on

- Docker: `NADI_DEBUG_TRACE=1 docker compose -p nadilive up -d` (or put `NADI_DEBUG_TRACE=1` in `.env`).
- Local: `NADI_DEBUG_TRACE=1 uvicorn app.main:app`.

Off (the default): nothing is written, and `/debug/trace` and `/api/debug/trace` answer 404.

## What is recorded

One record per patient turn of every call type (dose, welcome, inbound, test, setup, emergency check-back) and of the Ask Nadi
page. Each has: call id and kind, the step before, what was heard (or silence, or the tap), the readings (symptom ids and tier,
call-event intents, the Ask intent, whether the answer is health-related or out of scope, whether the model helper was used and
what it returned), the decision (for example `out_of_scope`, `unclear`, `escalate_doctor`), the exact lines Nadi said (phrase id
and text) and the events or alerts written (type, id). Older one-line records (`dose_voice`, `talk_voice` ...) remain.

The file is `data/runtime/debug_trace.log` (the Docker volume), one JSON object per line, rotated at about 2 MB to
`debug_trace.log.1`. Writing never raises and never blocks a call.

## Read it

- Browser: `http://localhost:8000/debug/trace` (newest first; Copy button; auto-refresh toggle). JSON: `/api/debug/trace?limit=50`.
- Terminal: `scripts/show_trace.sh` (last 20 turns from the compose project `nadilive`), `-n 50`, `-p other-project`,
  `-d data/runtime` for a local directory, `-f` to follow.

## Share a snippet

Press Copy on the page, or run `scripts/show_trace.sh -n 5`, and paste it. It contains the patient's words and names of
medicines: remove anything personal first.

To turn a bad turn into a regression case, copy its `heard` text into the routing eval: see [EVALS.md](EVALS.md) (`scripts/run_evals.py`).
