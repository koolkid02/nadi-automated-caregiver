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

echo "check: Phase 2 sample to schedule"
# stdlib only (urllib). Walks the printed sample the way the tests do: Correct at a read-back, the option equal
# to the value as read at a field (else the first), the first option at a duration, Keep at an unmatched name.
python3 - "$BASE" <<'PY'
import json, sys, urllib.error, urllib.request

base = sys.argv[1]


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, None


def choose(turn):
    aw = turn["awaiting"]
    ids = [o["id"] for o in aw["options"]]
    if aw["kind"] == "confirm":
        return "correct" if "correct" in ids else "keep"
    if aw["kind"] == "brand_free":
        return "keep"
    if aw["kind"] == "field":
        card = next(m for m in turn["view"]["medicines"] if m["id"] == aw["medicine_id"])
        as_read = card["fields"][aw["field"]]["value"]
        for option_id in ids:
            if as_read is not None and option_id.partition(":")[2] == str(as_read):
                return option_id
    return ids[0]


status, _ = call("PUT", "/api/patient", {
    "name": "Phase Two", "phone": "9876543210", "language": "en", "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780", "consent_calls": True, "consent_caregiver_view": True,
})
assert status == 200, f"PUT /api/patient answered {status}"

status, turn = call("POST", "/api/rx/sample/printed")
assert status == 200, f"POST /api/rx/sample/printed answered {status}"
rx_id = turn["prescription_id"]
for _ in range(60):
    if turn["status"] == "summary":
        break
    aw = turn["awaiting"]
    status, turn = call("POST", f"/api/rx/{rx_id}/answer", {
        "type": "choice", "value": choose(turn), "medicine_id": aw["medicine_id"],
        "expected_version": turn["version"],
    })
    assert status == 200, f"answer answered {status}"
else:
    raise AssertionError("never reached the summary")
assert turn["awaiting"]["kind"] == "summary", turn["awaiting"]

status, done = call("POST", f"/api/rx/{rx_id}/confirm", {"expected_version": turn["version"]})
assert status == 200 and done["status"] == "done", f"confirm answered {status}"

status, upcoming = call("GET", "/api/schedule/upcoming")
assert status == 200 and len(upcoming["groups"]) >= 1, f"no upcoming doses: {upcoming}"
notes = upcoming["provenance_notes"]
assert any(
    "Hand-written fixture (not recorded output)" in n or "Recorded Sarvam Document AI output" in n for n in notes
), f"no provenance label in {notes}"

status, _ = call("GET", f"/api/rx/{rx_id}/photo")
assert status == 404, f"the photo answered {status} after confirm, expected 404"
print(f"  saved {len(upcoming['groups'])} dose group(s); labels: {'; '.join(notes)}; photo is gone (404)")
PY

echo "check: Phase 2.1 chat to setup call to schedule"
# stdlib only (urllib), output captured before any grep (a pipe into grep -q hides the failure). Walks the no-key path:
# chat sample -> doubt taps -> the setup call rings -> Answer -> agreement, four meal times, plan -> Yes -> saved
# schedule, upcoming doses with the hand-written label, photo 404, chat stage agreed with a plan message.
python3 - "$BASE" <<'PY'
import json, sys, urllib.error, urllib.request

base = sys.argv[1]
check_audio = "audio" in sys.argv[2:]


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, None


def pick(chat):
    """The quick reply whose value equals the card value as read (a field question), else the first."""
    quick = chat["quick_replies"]
    for reply in quick:
        field, _, value = reply["id"].partition(":")
        card = next((m for m in chat["medicines"] if m["id"] == reply["medicine_id"]), None)
        if card is not None and field in card["fields"] and value and str(card["fields"][field]["value"]) == value:
            return reply
    return quick[0]


phrases = json.load(open("data/phrases_en.json", encoding="utf-8"))

status, _ = call("POST", "/api/demo/reset")  # no earlier call is busy; the clock is back to real time
assert status == 200, f"POST /api/demo/reset answered {status}"
status, patient = call("PUT", "/api/patient", {
    "name": "Phase Two Point One", "phone": "9876543210", "language": "en", "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780", "consent_calls": True, "consent_caregiver_view": True,
})
assert status == 200, f"PUT /api/patient answered {status}"
status, patient = call("GET", "/api/patient")
assert status == 200, f"GET /api/patient answered {status}"
profile = patient["patient"]["meal_times"]

status, chat = call("POST", "/api/chat/sample/printed")
assert status == 200, f"POST /api/chat/sample/printed answered {status}"
rx_id = chat["prescription_id"]
for _ in range(60):
    if chat["call"] and chat["call"].get("placed"):
        break
    assert chat["stage"] == "doubts" and chat["quick_replies"], f"the chat is stuck at {chat['stage']}: {chat['call']}"
    reply = pick(chat)
    status, chat = call("POST", f"/api/chat/{rx_id}/answer", {
        "type": "choice", "value": reply["id"], "medicine_id": reply["medicine_id"], "expected_version": chat["version"],
    })
    assert status == 200, f"chat answer answered {status}"
else:
    raise AssertionError("the chat never placed the setup call")
call_id = chat["call"]["call_id"]
assert chat["stage"] == "calling", chat["stage"]

status, phone = call("GET", "/api/phone/state")
assert status == 200 and phone["call"] and phone["call"]["id"] == call_id, phone
assert phone["call"]["state"] == "ringing" and phone["call"]["kind"] == "setup", phone["call"]

status, turn = call("POST", f"/api/calls/{call_id}/answer")
assert status == 200, f"answer answered {status}"
assert turn["say"][0]["text"] == phrases["setup_open"], turn["say"][0]["text"]  # the template: no medicine is named
audio_url = turn["say"][0].get("audio_url") or ""
if check_audio:
    if audio_url.startswith("/audio/"):
        with urllib.request.urlopen(base + audio_url, timeout=30) as resp:
            assert resp.status == 200 and resp.headers.get_content_type() == "audio/mpeg", resp.headers
        print("  setup call opening is committed Bulbul audio (audio/mpeg)")
    else:
        print("  setup audio not committed yet (the call falls back to the browser voice with captions)")


def reply(option_id):
    global turn
    status, turn = call("POST", f"/api/calls/{call_id}/setup-reply", {"option_id": option_id, "expected_version": turn["version"]})
    assert status == 200, f"setup-reply {option_id} answered {status}"


reply("yes")
for meal in ("breakfast", "lunch", "dinner", "bedtime"):
    ids = [o["id"] for o in turn["options"]]
    wanted = f"time:{profile[meal]}"
    assert wanted in ids, f"{meal}: the profile time {profile[meal]} is not offered in {ids}"
    reply(wanted)
assert any("I'll call you at" in s["text"] for s in turn["say"]), [s["text"] for s in turn["say"]]
reply("yes")
assert turn["ended"] and turn["say"][-1]["text"] == phrases["setup_agreed"], turn["say"]

status, upcoming = call("GET", "/api/schedule/upcoming")
assert status == 200 and len(upcoming["groups"]) >= 1, f"no upcoming doses: {upcoming}"
notes = upcoming["provenance_notes"]
assert any(
    "Hand-written fixture (not recorded output)" in n or "Recorded Sarvam Document AI output" in n for n in notes
), f"no provenance label in {notes}"
status, _ = call("GET", f"/api/rx/{rx_id}/photo")
assert status == 404, f"the photo answered {status} after the call, expected 404"
status, chat = call("GET", "/api/chat/state")
assert status == 200 and chat["stage"] == "agreed" and chat["plan_message"], chat["stage"]
print(f"  agreed on the call; saved {len(upcoming['groups'])} dose group(s); labels: {'; '.join(notes)}; photo is gone (404); chat stage agreed")
PY

echo "SMOKE OK"
