"""The simulated phone page (/phone): the served page and its scripts, the demo controls' API, and why a call may not ring."""

from tests.conftest import RX_PROFILE
from tests.test_dose_flow import agree_setup, dose_reply, next_slot, reach_meds, rows
from tests.test_setup_flow import open_chat_client


def source(client, path):
    res = client.get(path)
    assert res.status_code == 200, path
    return res.text


# -- the page and its scripts -----------------------------------------------------------------------------------------


def test_the_phone_page_is_a_simulation_with_demo_controls_outside_the_frame(client):
    html = source(client, "/phone")
    assert "Simulated phone. No real call is placed." in html
    assert 'id="ph-screen"' in html and 'id="ph-demo"' in html and 'id="ph-gate"' in html
    assert "Tap to enable sound" in html
    assert html.index('class="ph-frame"') < html.index('id="ph-demo"')  # the panel is a sibling after the frame, not inside it
    assert "/static/js/phone_main.js" in html and "/static/css/phone.css" in html
    for old in ('id="phone-pane"', 'id="app-header"', "Patient chat", "Dashboard"):
        assert old not in html


def test_phone_scripts_are_text_only_and_reuse_the_existing_call_helpers(client):
    for name in ("phone_main", "phone_call", "phone_audio", "phone_text"):
        js = source(client, f"/static/js/{name}.js")
        assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js, name
    call = source(client, "/static/js/phone_call.js")
    assert 'from "./voice_io.js"' in call and "speak(" in call and "setPlayback" in call
    for route in ("/dose-reply", "/dose-voice", "/setup-reply", "/setup-voice", "/reply-voice", "/hangup", "/api/phone/call-info/"):
        assert route in call, route
    assert 'role: "log"' in call and '"aria-live": "polite"' in call
    assert "ph-keypad" in call and "dtmf(" in call and "The keypad does nothing" not in call  # the note lives in the text module
    assert "The keypad does nothing in this demo." in source(client, "/static/js/phone_text.js")


def test_the_in_call_screen_is_a_hands_free_voice_call_with_no_reply_buttons_or_mic_button(client):
    call = source(client, "/static/js/phone_call.js")
    css = source(client, "/static/css/phone.css")
    text = source(client, "/static/js/phone_text.js")
    for old in ("ph-chip", "ph-mic", "Hold to talk", "holdToTalk", "pointerdown", "startLevelMeter"):
        assert old not in call and old not in css and old not in text, old
    assert "Hold to talk" not in source(client, "/phone")
    # the loop and its voice activity constants
    assert "const SILENCE_MS = 1200" in call and "const NO_SPEECH_FIRST_MS = 12000" in call and "const MAX_RECORD_MS = 15000" in call
    assert "startRecording" in call and "onSpeechEnd" in call and "onNoSpeech" in call and 'SILENCE_OPTION = "no_speech"' in call
    assert "listenSoon()" in call and "await speak(lines, words)" in call and "if (over || busy || (speaking && !duringSpeech) || muted" in call
    audio = source(client, "/static/js/phone_audio.js")
    assert "export function dtmf" in audio
    rec = source(client, "/static/js/recorder.js")
    assert "autoGainControl: true" in rec and "echoCancellation: true" in rec and "noiseSuppression: true" in rec
    # status area
    for words in ("Nadi is speaking", "Listening, speak now", "Thinking...", "Microphone muted", "Allow the microphone so Nadi can hear you"):
        assert words in text, words
    assert 'role: "status"' in call and "ph-status" in call and "micRetry" in call
    # Mute mutes the patient's microphone; Speaker is Nadi's volume
    assert "if (muted) stopListening();" in call and "setPlayback({ mute: false, speaker: loud })" in call
    assert "setPlayback({ mute: muted" not in call
    assert "prefers-reduced-motion" in css


def test_replies_are_tapped_only_in_the_demo_controls_and_consent_only_on_the_welcome_call(client):
    call = source(client, "/static/js/phone_call.js")
    main = source(client, "/static/js/phone_main.js")
    # the phone builds no option buttons from the turn's options; the Demo controls panel does
    assert "ph-consent-btn" in call and "const welcome = call.kind === \"test\" && call.slot_label === \"welcome\"" in call
    assert "if (consentPending) consent.hidden = false" in call
    # after her OK the card is removed and the welcome call listens like a dose call (no welcome exclusion in listenEnabled)
    assert "consent.remove()" in call
    assert "const listenEnabled = () => !consentPending && sttKnown" in call and "!welcome" not in call
    assert "so the welcome call does not listen" not in call
    # option buttons on the phone exist only for the escalation question and the no-microphone fallback (paintChoices)
    assert "function paintChoices" in call and "tapMode()" in call
    assert "hooks.demo" in call and "show = !over && !consentPending" in call
    assert "Demo replies" in main and "Demo only: reply without a microphone" in main
    assert "demoButton(option.label" in main and "paintDemoReplies" in main
    assert "OK, call me" in source(client, "/static/js/phone_text.js")


def test_phone_main_rings_with_a_synthesized_tone_and_follows_the_doorbell(client):
    main = source(client, "/static/js/phone_main.js")
    for event in ("call.incoming", "call.ended", "calls.reset", "clock.changed"):
        assert f'"{event}"' in main, event
    for route in ("/api/phone/home", "/api/phone/state", "/answer", "/decline", "/api/demo/ring-now", "/api/demo/skip"):
        assert route in main, route
    for words in ("Demo controls", "Show clock", "Skip 15 minutes", "Ring now", "Start the welcome call"):
        assert words in main, words
    assert "unlockAudio();" in main and main.index("unlockAudio();") < main.index('"/api/calls/" + call.id + "/answer"')
    audio = source(client, "/static/js/phone_audio.js")
    assert "createOscillator" in audio and "[440, 480]" in audio and "navigator.vibrate" in audio
    assert "export function startRing" in audio and "export function stopRing" in audio and "sessionStorage" in audio
    css = source(client, "/static/css/phone.css")
    assert "prefers-reduced-motion" in css and "width: 390px" in css and "max-width: 500px" in css


def test_the_phone_is_english_and_hindi_only(client):
    text = source(client, "/static/js/phone_text.js")
    assert "Tamil" not in text and "தமிழ்" not in text
    assert "Time for your" in text and "आपकी" in text


def test_voice_io_has_mute_and_speaker_controls(client):
    js = source(client, "/static/js/voice_io.js")
    assert "export function setPlayback" in js and "el.muted = muted" in js and "u.volume" in js


# -- the API ----------------------------------------------------------------------------------------------------------


def test_home_without_a_profile_says_to_save_one(client):
    home = client.get("/api/phone/home").json()
    assert home["patient"] is None and home["notifications"] == []
    assert home["ring"]["reason"] == "no_profile" and home["ring"]["mode"] == "blocked"
    assert client.post("/api/demo/ring-now").json()["rang"] is False


def test_without_consent_the_reason_is_shown_and_ring_now_starts_the_welcome_call(client):
    saved = client.put("/api/patient", json={**RX_PROFILE, "consent_calls": False})
    assert saved.status_code == 200, saved.text
    ring = client.get("/api/phone/home").json()["ring"]
    assert ring["mode"] == "welcome" and ring["reason"] == "no_consent"
    assert "welcome call has not recorded consent" in ring["message"]
    res = client.post("/api/demo/ring-now").json()
    assert res["rang"] is True and res["mode"] == "welcome"
    call = client.get("/api/phone/state").json()["call"]
    assert call["state"] == "ringing" and call["kind"] == "test" and call["slot_label"] == "welcome"
    info = client.get(f"/api/phone/call-info/{call['id']}").json()
    assert info["kind"] == "test" and info["state"] == "ringing" and info["medicines"] == []
    # While it rings Ring now has nothing more to do.
    assert client.get("/api/phone/home").json()["ring"]["reason"] == "busy"
    assert client.post("/api/demo/ring-now").json()["rang"] is False


def test_with_consent_and_no_schedule_ring_now_places_a_test_call(client):
    assert client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True}).status_code == 200
    assert client.get("/api/phone/home").json()["ring"]["mode"] == "test"
    res = client.post("/api/demo/ring-now").json()
    assert res["rang"] is True and res["mode"] == "test"
    call = client.get("/api/phone/state").json()["call"]
    assert call["kind"] == "test" and call["slot_label"] == "test"


def test_reminders_off_blocks_ring_now_with_the_reason(client):
    assert client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True}).status_code == 200
    from app.db.connection import connect

    conn = connect(client.app.state.settings.db_path)
    try:
        conn.execute("INSERT OR REPLACE INTO patient_settings (patient_id, reminders, updated_at) VALUES (1, 0, '2026-12-12T00:00:00+00:00')")
        conn.commit()
    finally:
        conn.close()
    ring = client.get("/api/phone/home").json()["ring"]
    assert ring["reason"] == "reminders_off" and "reminders are switched off" in ring["message"]
    assert client.post("/api/demo/ring-now").json() == {"rang": False, "call_id": None, "mode": "blocked", "reason": "reminders_off", "message": ring["message"]}


def test_ring_now_with_a_schedule_rings_the_next_dose_call_and_names_the_medicines(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    home = client.get("/api/phone/home").json()
    assert home["ring"]["mode"] == "dose" and home["ring"]["next_at_label"]
    res = client.post("/api/demo/ring-now").json()
    assert res["rang"] is True and res["mode"] == "dose" and res["call_id"]
    info = client.get(f"/api/phone/call-info/{res['call_id']}").json()
    assert info["kind"] == "dose" and info["state"] == "ringing" and info["medicines"]
    # It is the real call: answering it and tapping Taken ends it with the real outcome.
    turn = reach_meds(client, res["call_id"])
    assert dose_reply(client, res["call_id"], "taken", turn["version"]).status_code == 200
    ended = client.get(f"/api/phone/call-info/{res['call_id']}").json()
    assert ended["outcome"] == "taken"
    notes = client.get("/api/phone/home").json()["notifications"]
    assert notes[0]["call_id"] == res["call_id"] and notes[0]["missed"] is False and notes[0]["medicines"]


def test_a_ring_nobody_answers_is_a_missed_call_notification_until_a_later_call_is_answered(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first = client.post("/api/demo/ring-now").json()
    assert first["rang"] is True
    skipped = client.post("/api/demo/skip").json()  # 15 minutes later the 30 s ring is over: no_answer
    assert skipped["clock"]["offset_seconds"] != 0
    notes = client.get("/api/phone/home").json()["notifications"]
    assert notes[0]["call_id"] == first["call_id"] and notes[0]["missed"] is True and notes[0]["outcome"] == "no_answer"
    # The one re-call is the Call back: answer it and the missed call is cleared.
    again = client.post("/api/demo/ring-now").json()
    assert again["rang"] is True
    reach_meds(client, again["call_id"])
    ids = [n["call_id"] for n in client.get("/api/phone/home").json()["notifications"] if n["missed"]]
    assert first["call_id"] not in ids


def test_a_declined_call_is_not_shown_as_missed(client):
    assert client.put("/api/patient", json={**RX_PROFILE, "consent_calls": True}).status_code == 200
    call_id = client.post("/api/demo/ring-now").json()["call_id"]
    assert client.post(f"/api/calls/{call_id}/decline").status_code == 200
    assert client.get("/api/phone/home").json()["notifications"] == []


def test_hangup_ends_an_active_call_as_abandoned_and_never_marks_a_dose_taken(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    call_id = client.post("/api/demo/ring-now").json()["call_id"]
    assert client.post(f"/api/calls/{call_id}/hangup").status_code == 409  # still ringing: that is Decline, not Hang up
    reach_meds(client, call_id)
    done = client.post(f"/api/calls/{call_id}/hangup")
    assert done.status_code == 200 and done.json() == {"call_id": call_id, "outcome": "abandoned"}
    assert client.get(f"/api/phone/call-info/{call_id}").json()["outcome"] == "abandoned"
    assert rows(client, "SELECT status FROM dose_slots")[0]["status"] != "taken"
    assert client.post(f"/api/calls/{call_id}/hangup").status_code == 409


def test_unknown_call_info_is_404(client):
    assert client.get("/api/phone/call-info/999").status_code == 404


def test_skip_moves_the_clock_fifteen_minutes(client):
    before = client.get("/api/clock").json()["offset_seconds"]
    res = client.post("/api/demo/skip").json()
    assert 14 * 60 < res["clock"]["offset_seconds"] - before < 16 * 60


# -- reset clock ------------------------------------------------------------------------------------------------------


def test_reset_clock_sets_the_offset_to_zero_and_persists_it(client):
    from datetime import datetime, timezone

    client.app.state.clock._set(7200.0)
    assert client.get("/api/clock").json()["offset_seconds"] == 7200.0
    res = client.post("/api/demo/reset-clock")
    assert res.status_code == 200 and res.json()["offset_seconds"] == 0 and res.json()["offset_label"] == ""
    assert client.app.state.clock.offset_seconds == 0
    assert rows(client, "SELECT value FROM app_state WHERE key = 'clock_offset_seconds'")[0]["value"] == "0.0"
    assert abs((client.app.state.clock.now() - datetime.now(timezone.utc)).total_seconds()) < 5


def test_the_demo_panel_has_a_reset_clock_button_and_an_ahead_hint():
    from pathlib import Path

    js = Path("app/web/js/phone_main.js").read_text()
    assert 'demoButton("Reset clock to real time"' in js and "/api/demo/reset-clock" in js
    assert "The demo clock is ahead of real time" in js and "ahead of" in js


def test_ring_now_still_works_after_a_reset_and_stale_future_calls_do_not_block_or_crash(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    first = client.post("/api/demo/ring-now").json()
    assert first["rang"] is True  # a ringing call created while the clock was ahead
    client.post("/api/demo/skip")
    assert client.post("/api/demo/reset-clock").json()["offset_seconds"] == 0
    # the clock is now real time, far before the old calls: the tick must not crash or double-ring
    assert client.post("/api/demo/skip").status_code == 200
    ringing = [r for r in rows(client, "SELECT id FROM calls WHERE state IN ('ringing', 'active')")]
    assert len(ringing) <= 1
    client.post("/api/demo/reset-clock")
    assert client.post("/api/demo/ring-now").status_code == 200
    # a ringing call from the "future" is ended on reset, never left to block the line
    client.app.state.clock._set(86400.0)
    again = client.post("/api/demo/ring-now").json()
    if again["rang"]:
        client.post("/api/demo/reset-clock")
        row = rows(client, "SELECT state, outcome FROM calls WHERE id = %d" % again["call_id"])[0]
        assert row["state"] == "ended" and row["outcome"] == "declined"
    assert client.post("/api/demo/ring-now").status_code == 200
