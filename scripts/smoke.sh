#!/usr/bin/env bash
# End-to-end Compose smoke in an isolated project (nadi-smoke, port 8765, no key).
# Never touches the developer's own nadi-data volume; tears everything down with -v.
set -euo pipefail
cd "$(dirname "$0")/.."

export SARVAM_API_KEY=
export APP_PORT=8765
PROJECT=nadi-smoke
BASE="http://127.0.0.1:${APP_PORT}"

cleanup() {
  docker compose -p "$PROJECT" down -v >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker compose -p "$PROJECT" up -d --build --wait

echo "check: /health"
curl -fsS "$BASE/health" | grep -q '"ok"'

echo "check: /api/capabilities"
caps=$(curl -fsS "$BASE/api/capabilities")
echo "$caps" | grep -q 'demo mode'
test "$(echo "$caps" | grep -o '"mode":"demo"' | wc -l | tr -d ' ')" = "4"

echo "check: GET /"
curl -fsS "$BASE/" | grep -q 'id="mode-badge"'

echo "check: PUT /api/patient"
curl -fsS -X PUT "$BASE/api/patient" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Smoke Test","phone":"9876543210","language":"en","caregiver_name":"Care Giver","caregiver_phone":"9123456780"}' \
  >/dev/null

echo "check: /api/events is a text/event-stream"
# curl stops at --max-time on purpose (the stream never ends), so its exit code (28) is
# ignored; only the headers matter.
sse_headers=$(curl -sS -m 2 -D - -o /dev/null "$BASE/api/events" 2>/dev/null || true)
echo "$sse_headers" | grep -qi 'content-type: text/event-stream' || {
  echo "FAIL: /api/events did not answer with text/event-stream" >&2
  exit 1
}

echo "restart the container"
docker compose -p "$PROJECT" restart nadi
docker compose -p "$PROJECT" up -d --wait

echo "check: profile survived the restart"
curl -fsS "$BASE/api/patient" | grep -q 'Smoke Test'

echo "check: time travel rings the phone, Answer, reply"
JSON='Content-Type: application/json'
curl -fsS -X PUT "$BASE/api/patient" -H "$JSON" \
  -d '{"name":"Smoke Test","phone":"9876543210","language":"en","caregiver_name":"Care Giver","caregiver_phone":"9123456780","consent_calls":true,"consent_caregiver_view":true}' \
  >/dev/null
curl -fsS -X POST "$BASE/api/demo/time-travel" | grep -q '"rang":true'
state=$(curl -fsS "$BASE/api/phone/state")
echo "$state" | grep -q 'ringing'
call_id=$(echo "$state" | python3 -c 'import json,sys; print(json.load(sys.stdin)["call"]["id"])')
curl -fsS -X POST "$BASE/api/calls/$call_id/answer" | grep -q 'test call'
curl -fsS -X POST "$BASE/api/calls/$call_id/reply" -H "$JSON" -d '{"type":"choice","value":"OK"}' | grep -q '"ended":true'

echo "check: the scheduler runs (one worker)"
app_logs=$(docker compose -p "$PROJECT" logs nadi 2>&1)
echo "$app_logs" | grep -q 'scheduler started'

echo "SMOKE OK"
