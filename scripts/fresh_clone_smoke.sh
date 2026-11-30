#!/usr/bin/env bash
# Prove a fresh clone with NO keys and no .env runs the whole Phase 1 and Phase 2 path (INFRA-01, ROADMAP SC1-SC4).
#
# It clones the committed HEAD (so commit your assets first; a dirty tree is refused),
# starts Compose project nadi-fresh on port 8766 with SARVAM_API_KEY empty, checks the
# path with curl, and always tears the project and the temp clone down.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "FAIL: tracked files have uncommitted changes - commit first, the clone only sees commits" >&2
  exit 1
fi

export SARVAM_API_KEY=
export APP_PORT=8766
export NADI_ENABLE_PROBE=false
PROJECT=nadi-fresh
BASE="http://127.0.0.1:${APP_PORT}"
JSON='Content-Type: application/json'

CLONE=$(mktemp -d)
cleanup() {
  (cd "$CLONE/repo" 2>/dev/null && docker compose -p "$PROJECT" down -v >/dev/null 2>&1) || true
  rm -rf "$CLONE"
}
trap cleanup EXIT

git clone --no-local --quiet . "$CLONE/repo"
cd "$CLONE/repo"
test ! -e .env || { echo "FAIL: .env is tracked in the repo" >&2; exit 1; }

echo "check: no key value and no credential header name in tracked files"
if git grep -nE 'SARVAM_API_KEY=[A-Za-z0-9]' >/dev/null; then
  echo "FAIL: a key value is committed" >&2
  exit 1
fi
if git grep -n 'api-subscription-key' -- data '.planning/phases/*/01-PROBES.md' >/dev/null 2>&1; then
  echo "FAIL: the credential header name is in a committed demo file" >&2
  exit 1
fi

docker compose -p "$PROJECT" up -d --build --wait

echo "check: /api/capabilities has four demo modes and the demo title"
caps=$(curl -fsS "$BASE/api/capabilities")
echo "$caps" | grep -q 'demo mode'
test "$(echo "$caps" | grep -o '"mode":"demo"' | wc -l | tr -d ' ')" = "4"

echo "check: GET /caregiver has the demo badge, GET / is the chat"
curl -fsS "$BASE/caregiver" | grep -q 'id="mode-badge"'
curl -fsS "$BASE/" | grep -q 'id="pa-thread"'

echo "check: samples"
samples=$(curl -fsS "$BASE/api/samples")
python3 - "$samples" <<'PY'
import json, sys
tiles = json.loads(sys.argv[1])["samples"]
assert [t["id"] for t in tiles] == ["printed", "neat", "messy"], tiles
PY
if [ -f data/samples/fixtures/printed.json ] && [ -f data/samples/fixtures/neat.json ] && [ -f data/samples/fixtures/messy.json ]; then
  # Fixtures are committed; the photos are a user action, so has_image may be false.
  python3 - "$samples" <<'PY'
import json, sys
tiles = json.loads(sys.argv[1])["samples"]
for t in tiles:
    assert t["has_fixture"], t
missing = [t["id"] for t in tiles if not t["has_image"]]
if missing:
    print("  photos not added yet: " + ", ".join(missing))
PY
  printed_view=$(curl -fsS "$BASE/api/samples/printed")
  if echo "$printed_view" | grep -q 'Recorded Sarvam Document AI output'; then
    echo "  fixtures are committed: saw the label 'Recorded Sarvam Document AI output'"
  elif echo "$printed_view" | grep -q 'Hand-written fixture (not recorded output)'; then
    echo "  fixtures are committed: saw the label 'Hand-written fixture (not recorded output)'"
  else
    echo "FAIL: /api/samples/printed carries neither the recorded nor the hand-written label" >&2
    exit 1
  fi
  echo "$printed_view" | grep -q '"status":"ok"'
  caps_detail=$(echo "$caps" | python3 -c 'import json,sys; print(json.load(sys.stdin)["capabilities"]["vision"]["detail"])')
  case "$caps_detail" in
    Hand-written*"(not recorded output)"|"Recorded output for"*) echo "  vision capability: $caps_detail" ;;
    *) echo "FAIL: vision capability detail is '$caps_detail'" >&2; exit 1 ;;
  esac
else
  curl -fsS "$BASE/api/samples/printed" | grep -q '"status":"missing"'
  echo "  fixtures not recorded yet: the viewer reports status missing (run the Document AI probe)"
fi

echo "check: PUT /api/patient with call consent"
curl -fsS -X PUT "$BASE/api/patient" -H "$JSON" \
  -d '{"name":"Fresh Clone","phone":"9876543210","language":"en","caregiver_name":"Care Giver","caregiver_phone":"9123456780","consent_calls":true,"consent_caregiver_view":true}' \
  >/dev/null

echo "check: time travel rings the phone"
curl -fsS -X POST "$BASE/api/demo/time-travel" | grep -q '"rang":true'
call_id=$(curl -fsS "$BASE/api/phone/state" | python3 -c 'import json,sys; print(json.load(sys.stdin)["call"]["id"])')

echo "check: Answer carries committed Bulbul audio, served as audio/mpeg"
answer=$(curl -fsS -X POST "$BASE/api/calls/$call_id/answer")
audio_url=$(echo "$answer" | python3 -c 'import json,sys; print(json.load(sys.stdin)["say"][0]["audio_url"] or "")')
case "$audio_url" in
  /audio/*) ;;
  *) echo "FAIL: answer audio_url is '$audio_url', expected /audio/..." >&2; exit 1 ;;
esac
audio_headers=$(curl -fsS -D - -o /dev/null "$BASE$audio_url")
echo "$audio_headers" | head -1 | grep -q ' 200'
echo "$audio_headers" | grep -qi 'content-type: audio/mpeg'

echo "check: tap reply OK ends the call"
curl -fsS -X POST "$BASE/api/calls/$call_id/reply" -H "$JSON" -d '{"type":"choice","value":"OK"}' | grep -q '"ended":true'

echo "check: the probe endpoint is off by default"
code=$(curl -sS -o /dev/null -w '%{http_code}' -X POST "$BASE/api/probe/stt")
test "$code" = "403" || { echo "FAIL: /api/probe/stt answered $code, expected 403" >&2; exit 1; }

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
python3 - "$BASE" audio <<'PY'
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

echo "check: Phase 3 dose call, meal question, Taken (committed audio when pregenerated)"
# The same dose block as scripts/smoke.sh (no restart here), with the audio argument: the dose_meal_ask line has a
# committed file once scripts/pregen_audio.py was run; the greeting holds the patient's name and never has one.
python3 - "$BASE" audio <<'PY'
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

echo "FRESH CLONE OK"
