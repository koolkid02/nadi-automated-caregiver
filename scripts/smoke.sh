#!/usr/bin/env bash
# End-to-end Compose smoke in an isolated project (nadi-smoke, port 8765, no key).
# Never touches the developer's own nadi-data volume; tears everything down with -v.
set -euo pipefail
cd "$(dirname "$0")/.."

export SARVAM_API_KEY=
export APP_PORT=8765
PROJECT=nadi-smoke
BASE="http://127.0.0.1:${APP_PORT}"

HANDOFF=$(mktemp)
cleanup() {
  rm -f "$HANDOFF"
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

echo "check: GET /caregiver has the demo badge, GET / is the chat"
curl -fsS "$BASE/caregiver" | grep -q 'id="mode-badge"'
curl -fsS "$BASE/" | grep -q 'id="pa-thread"'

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

echo "check: Phase 3 dose call, Taken, restart, no double ring"
# Block A (stdlib only, urllib): Next slot rings a dose call, Answer, the meal question (a before-food call has none: it
# is answered Taken and the next ring is taken instead, so the check holds at any time of day), Eaten, Skip, the medicine
# line, Taken, and Today's doses says "Confirmed by patient on call". Each reply quotes the version of the turn it answers.
# It writes the call ids it saw to $HANDOFF for block B. The restart goes between the two blocks.
python3 - "$BASE" "handoff=$HANDOFF" <<'PY'
import json, sys, urllib.error, urllib.request

base = sys.argv[1]
handoff = next((a[len("handoff="):] for a in sys.argv[2:] if a.startswith("handoff=")), None)
check_audio = "audio" in sys.argv[2:]


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, None


def ids(turn):
    return [o["id"] for o in turn["options"]]


def phrase_ids(turn):
    return [s["phrase_id"] for s in turn["say"]]


def reply(call_id, turn, option_id):
    status, nxt = call("POST", f"/api/calls/{call_id}/dose-reply", {"option_id": option_id, "expected_version": turn["version"]})
    assert status == 200, f"dose-reply {option_id} answered {status}"
    return nxt


status, patient = call("GET", "/api/patient")
assert status == 200 and patient["patient"]["consent_calls"] and patient["patient"]["consent_caregiver_view"], patient

call_id = turn = None
for _ in range(4):  # at most one before-food ring comes before an after-food one in the printed sample's day
    status, ring = call("POST", "/api/demo/time-travel")
    assert status == 200 and ring["rang"] is True, f"Next slot did not ring: {status} {ring}"
    status, phone = call("GET", "/api/phone/state")
    assert status == 200 and phone["call"] and phone["call"]["id"] == ring["call_id"], phone
    assert phone["call"]["kind"] == "dose" and phone["call"]["state"] == "ringing", phone["call"]
    call_id = ring["call_id"]
    status, turn = call("POST", f"/api/calls/{call_id}/answer")
    assert status == 200, f"answer answered {status}"
    if ids(turn) == ["eaten", "not_eaten"]:
        break
    assert ids(turn) == ["taken", "not_yet"], ids(turn)  # a before-food ring: answer it and take the next slot
    turn = reply(call_id, turn, "taken")
    assert turn["ended"] is True, turn
else:
    raise AssertionError("no after-food dose call with the meal question rang")

assert phrase_ids(turn) == ["dose_greet", "dose_meal_ask"], phrase_ids(turn)
meal_ask = turn["say"][1]
turn = reply(call_id, turn, "eaten")
assert phrase_ids(turn) == ["dose_food_ask"] and ids(turn) == ["skip"], (phrase_ids(turn), ids(turn))
turn = reply(call_id, turn, "skip")
assert phrase_ids(turn) == ["dose_meds"] and "Dolo 650" in turn["say"][0]["text"], turn["say"]
assert ids(turn) == ["taken", "not_yet"], ids(turn)
turn = reply(call_id, turn, "taken")
assert turn["ended"] is True and turn["say"][0]["text"] == "Thank you.", turn

status, today = call("GET", "/api/doses/today")
assert status == 200, f"/api/doses/today answered {status}"
labels = [d["status_label"] for d in today["doses"]]
assert "Confirmed by patient on call" in labels, labels

if check_audio:
    audio_url = meal_ask.get("audio_url") or ""
    if audio_url.startswith("/audio/"):
        with urllib.request.urlopen(base + audio_url, timeout=30) as resp:
            assert resp.status == 200 and resp.headers.get_content_type() == "audio/mpeg", resp.headers
        print("  dose meal question is committed Bulbul audio (audio/mpeg)")
    else:
        print("  dose audio not committed yet (the call falls back to the browser voice with captions)")

status, recent = call("GET", "/api/calls/recent")
assert status == 200, f"/api/calls/recent answered {status}"
seen = [c["id"] for c in recent["calls"]]
assert call_id in seen, seen
if handoff:
    with open(handoff, "w", encoding="utf-8") as out:
        json.dump({"call_id": call_id, "recent": seen, "labels": labels}, out)
print(f"  dose call {call_id} rang, Answer, meal question, Eaten, Skip, medicine line, Taken: Today's doses says Confirmed by patient on call")
PY

echo "restart the container (dose call confirmed, nothing waiting)"
docker compose -p "$PROJECT" restart nadi
docker compose -p "$PROJECT" up -d --wait

python3 - "$BASE" "handoff=$HANDOFF" <<'PY'
import json, sys, time, urllib.error, urllib.request

base = sys.argv[1]
handoff = next(a[len("handoff="):] for a in sys.argv[2:] if a.startswith("handoff="))
before = json.load(open(handoff, encoding="utf-8"))


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, None


status, today = call("GET", "/api/doses/today")
assert status == 200, f"/api/doses/today answered {status}"
labels = [d["status_label"] for d in today["doses"]]
assert "Confirmed by patient on call" in labels, f"the confirmed dose was lost across the restart: {labels}"
assert labels == before["labels"], f"Today's doses changed across the restart: {before['labels']} -> {labels}"

status, phone = call("GET", "/api/phone/state")
assert status == 200 and phone == {"call": None}, f"a call is ringing after the restart: {phone}"

time.sleep(7)  # at least one 5 s scheduler tick
status, recent = call("GET", "/api/calls/recent")
assert status == 200, f"/api/calls/recent answered {status}"
after = [c["id"] for c in recent["calls"]]
assert after == before["recent"], f"a scheduler tick added a call after the restart: {before['recent']} -> {after}"

status, ring = call("POST", "/api/demo/time-travel")
assert status == 200 and ring["rang"] is True, f"Next slot did not ring after the restart: {status} {ring}"
assert ring["call_id"] != before["call_id"] and ring["call_id"] not in before["recent"], (ring["call_id"], before)
status, phone = call("GET", "/api/phone/state")
assert status == 200 and phone["call"] and phone["call"]["id"] == ring["call_id"] and phone["call"]["state"] == "ringing", phone
status, _ = call("POST", f"/api/calls/{ring['call_id']}/decline")
assert status == 200, f"decline answered {status}"
print(f"  after the restart: Today's doses unchanged, nothing rang, a tick added no call; Next slot rang call {ring['call_id']} (not {before['call_id']}); declined")
PY

echo "check: Phase 3.1 patient app"
# stdlib only (urllib), output captured before any check. No key, no provider: the patient page, the greeting, the fixed line,
# the warning line with its caregiver alert and, when a plan is saved, the repeated plan.
python3 - "$BASE" <<'PY'
import json, sys, urllib.error, urllib.request

base = sys.argv[1]


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def call_json(method, path, body=None):
    status, raw = call(method, path, body)
    return status, (json.loads(raw) if raw else None)


phrases = json.load(open("data/phrases_en.json", encoding="utf-8"))

for path in ("/", "/app"):
    status, page = call("GET", path)
    assert status == 200 and b'id="pa-thread"' in page, f"GET {path} answered {status}"
status, page = call("GET", "/caregiver")
assert status == 200 and b'id="caregiver-pane"' in page, f"GET /caregiver answered {status}"

status, _ = call_json("POST", "/api/demo/reset")
assert status == 200, f"POST /api/demo/reset answered {status}"
status, _ = call_json("PUT", "/api/patient", {
    "name": "Smoke Patient", "phone": "9876543210", "language": "en", "caregiver_name": "Care Giver",
    "caregiver_phone": "9123456780", "consent_calls": True, "consent_caregiver_view": True,
})
assert status == 200, f"PUT /api/patient answered {status}"

status, state = call_json("GET", "/api/app/state")
assert status == 200, f"GET /api/app/state answered {status}"
greeting = phrases["app_greeting"].replace("{name}", "Smoke Patient")
assert state["messages"][0]["text"] == greeting, state["messages"][0]

# The composer talks small talk: a bare greeting is answered by first name whether or not a plan is saved; before a plan
# a mention of the doctor and anything else get the fixed get-well and help lines, after one they get the plan-scoped
# fixed line. The typed medicine path never reads a greeting as a medicine.
status, config = call_json("GET", "/api/app/ask-config")
assert status == 200 and config["talk"] is True, (status, config)
hello = phrases["smalltalk_greeting"].replace("{name}", "Smoke")
status, answer = call_json("POST", "/api/app/ask", {"text": "Hi"})
assert status == 200 and answer["kind"] == "talk" and answer["answer"] == hello, (status, answer)
status, answer = call_json("POST", "/api/app/ask", {"text": "I went to the doctor"})
want = (phrases["app_ask_fixed"], "fixed") if config["enabled"] else (phrases["smalltalk_health"], "talk")
assert status == 200 and (answer["answer"], answer["kind"]) == want, (status, answer)
status, answer = call_json("POST", "/api/app/ask", {"text": "can I take two tablets"})
want = (phrases["app_ask_fixed"], "fixed") if config["enabled"] else (phrases["smalltalk_other"], "talk")
assert status == 200 and (answer["answer"], answer["kind"]) == want, (status, answer)
status, typed = call_json("POST", "/api/chat/typed", {"text": "Hi"})
assert status == 422 and typed["detail"] == hello, (status, typed)

status, answer = call_json("POST", "/api/app/ask", {"text": "I have chest pain"})
assert status == 200 and answer["kind"] == "warning" and answer["answer"] == phrases["call_warning"], (status, answer)
status, alerts = call_json("GET", "/api/alerts")
assert status == 200 and any(a["kind"] == "warning" for a in alerts["alerts"]), alerts

status, upcoming = call_json("GET", "/api/schedule/upcoming")
assert status == 200, f"GET /api/schedule/upcoming answered {status}"
plan_checked = False
if upcoming["groups"]:
    status, answer = call_json("POST", "/api/app/ask", {"text": "Repeat the plan"})
    assert status == 200 and answer["kind"] == "plan" and answer["answer"].startswith("Here is your plan:"), (status, answer)
    plan_checked = True

status, _ = call_json("POST", "/api/demo/reset")
assert status == 200, f"POST /api/demo/reset answered {status}"
print(f"  chat home, greeting, small talk, typed-Hi guard and warning line ok; repeat-the-plan {'ok' if plan_checked else 'skipped (no saved plan)'}")
PY

echo "SMOKE OK"
