import pytest


@pytest.mark.parametrize("path", ["/caregiver", "/dashboard"])
def test_caregiver_pages_have_both_panes(client, path):
    res = client.get(path)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert 'id="caregiver-pane"' in res.text
    assert 'id="phone-pane"' in res.text


def test_the_first_page_is_the_patient_chat(client):
    res = client.get("/app")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    html = res.text
    assert 'id="pa-thread"' in html and 'id="pa-dock"' in html and 'id="pa-overlay"' in html
    assert "/static/js/patient.js" in html
    assert 'id="caregiver-pane"' not in html and 'id="phone-pane"' not in html


def test_the_old_first_page_is_the_caregiver_page(client):
    html = client.get("/caregiver").text
    assert 'id="caregiver-pane"' in html and 'id="mode-badge"' in html


def test_phone_page_is_the_simulated_phone_only(client):
    res = client.get("/phone")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert 'id="ph-screen"' in res.text and 'id="ph-demo"' in res.text
    assert 'id="caregiver-pane"' not in res.text and 'id="phone-pane"' not in res.text
    assert 'id="app-header"' not in res.text  # the old shell tabs are gone from this page


@pytest.mark.parametrize("path", ["/caregiver", "/dashboard"])
def test_every_page_has_header_and_safe_title(client, path):
    html = client.get(path).text
    assert 'id="app-header"' in html
    # Safe default before any JS runs: the title says demo mode.
    assert "<title>Nadi — demo mode</title>" in html
    assert "/static/js/app.js" in html


@pytest.mark.parametrize("name", ["app", "header", "phone", "chat", "dashboard", "setup", "confirm", "voice_io", "upcoming", "upload"])
def test_js_modules_are_served(client, name):
    res = client.get(f"/static/js/{name}.js")
    assert res.status_code == 200


def test_css_is_served(client):
    assert client.get("/static/css/app.css").status_code == 200


def test_header_module_wires_capabilities_and_nav(client):
    js = client.get("/static/js/header.js").text
    assert "/api/capabilities" in js
    assert "aria-expanded" in js
    for href in ("/setup", "/phone", "/dashboard"):
        assert f'"{href}"' in js


def test_pill_rule_no_key_means_four_demo_capabilities(client):
    # INFRA-02: with no key the pill reads Demo mode, so every capability must be demo.
    body = client.get("/api/capabilities").json()
    assert body["demo"] is True
    assert "demo mode" in body["title"].lower()
    modes = [c["mode"] for c in body["capabilities"].values()]
    assert modes == ["demo"] * 4
    assert list(body["capabilities"]) == ["vision", "stt", "tts", "llm"]


def test_pill_never_live_while_any_capability_is_demo(client):
    # The page-side rule: the pill may read "Live" only if no capability is demo.
    js = client.get("/static/js/header.js").text
    assert 'ORDER.every(isLive) ? "Live"' in js
    assert '"Partly live" : "Demo mode"' in js
    assert 'mode === "live"' in js


# ---- recorder startup failure and overlapping presses (review WR-07) --------------
# The JS has no browser test harness here, so these pin the guards in the served source.


def test_recorder_releases_the_microphone_when_recorder_setup_fails(client):
    js = client.get("/static/js/recorder.js").text
    ctor = js.index("recorder = new MediaRecorder(")
    start = js.index("recorder.start();")
    # stopTracks(stream) runs in a catch after each of the two setup steps, then rethrows.
    assert "stopTracks(stream);\n    throw err;" in js[ctor:start]
    assert js.count("stopTracks(stream);\n    throw err;") == 2
    assert js.index("try {\n    recorder.start();") < start


@pytest.mark.parametrize("name", ["phone", "probe", "voice_io"])
def test_hold_to_talk_cannot_open_a_second_recorder(client, name):
    js = client.get(f"/static/js/{name}.js").text
    assert "let starting = false;" in js and "let sending = false;" in js
    assert "recording || sending) return;" in js
    assert "if (starting) {" in js  # a press during a pending start reuses it
    assert "} finally {\n      starting = false;" in js
    assert "} finally {\n      sending = false;" in js


# ---- the confirmation screen (plan 02-05): pins on the served source, there is no browser harness -------------


def test_confirm_screen_is_text_only_and_wired_to_the_routes(client):
    js = client.get("/static/js/confirm.js").text
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js
    for route in ("/answer", "/confirm", "/reopen", "/abandon"):
        assert route in js
    assert "expected_version" in js
    assert "provenance_line" in js  # the hand-written fixture label (D-16) is rendered
    assert '"check"' in js or " check" in js  # a doubtful field says so in words


def test_confirm_screen_holds_the_mic_for_at_most_15_seconds_and_says_when_it_cannot(client):
    js = client.get("/static/js/confirm.js").text
    assert "holdToTalk(mic" in js and "MAX_VOICE_MS = 15000" in js
    assert "/answer-voice" in js and '"rec." + recorded.ext' in js
    assert "Voice needs localhost or HTTPS" in js  # an insecure origin gets a hint, never a dead mic
    assert "You said: " in js
    assert "mic.disabled = busy || speaking" in js  # half-duplex: not while Nadi is speaking


def test_confirm_screen_has_an_english_hindi_switch_wired_to_the_language_route(client):
    js = client.get("/static/js/confirm.js").text
    assert '["en", "English"]' in js and '["hi", "हिन्दी"]' in js
    assert "/language" in js and "expected_version: turn.version" in js


def test_voice_module_never_hardcodes_a_voice_name_and_always_shows_captions(client):
    js = client.get("/static/js/voice_io.js").text
    assert "innerHTML" not in js
    assert "getVoices" in js and "v.lang.toLowerCase().startsWith(lang)" in js
    assert "voice.name" not in js and 'name ===' not in js
    assert 'node("p", "caption", say.text)' in js


def test_samples_module_starts_a_session_and_resumes_one(client):
    js = client.get("/static/js/samples.js").text
    assert "/api/rx/sample/" in js and "/api/rx/active" in js
    assert "unlockAudio()" in js
    assert "Escape" in js and "overlay" in js


# ---- the chat and the setup call on the phone (plan 02.1-02): pins on the served source ------------------------


def test_chat_screen_is_text_only_and_rebuilds_from_the_server(client):
    js = client.get("/static/js/chat.js").text
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js
    assert "export function mountChat" in js
    assert "/api/chat/state" in js and "/api/chat/sample/" in js
    assert "expected_version: chat.version" in js  # an answer quotes the version it saw
    for event in ("setup.changed", "call.ended", "schedule.changed"):
        assert event in js
    assert "message.label" in js  # the hand-written fixture label stays on the sample


def test_phone_mounts_the_chat_and_answers_a_setup_call_through_setup_reply(client):
    js = client.get("/static/js/phone.js").text
    assert "mountChat(" in js and "/setup-reply" in js
    assert "expected_version: turn.version" in js and "option_id: option.id" in js
    assert "Nadi is calling to set up your medicines" in js
    assert "innerHTML" not in js
    # The setup call holds the same hold-to-talk mic as the other calls (plan 02.1-06), wired to its own voice route.
    setup = js[js.index("async function renderActiveSetup") : js.index("async function onSetupReply")]
    assert "canRecord()" in setup and "wireMic(call, mic, countdown, card, lines, replies, setupVoice(turn))" in setup
    assert "mic.disabled = true; // half-duplex" in setup and "mic.disabled = false" in setup
    assert '"/setup-voice"' in js and 'String(turn.version)' in js and "voice.send(call," in js


# ---- the refusal and Call again (plan 02.1-03): pins on the served source --------------------------------------


def test_dashboard_shows_the_setup_call_card_and_the_refusal_toast(client):
    js = client.get("/static/js/dashboard.js").text
    assert "/api/setup/status" in js and "Setup call" in js
    assert "setup.changed" in js and "alert.created" in js
    assert '"Nadi: " + data.message' in js  # the simulated caregiver notification
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js
    for words in ("Setup agreed", "Said no on the setup call", "Asked to be called later"):
        assert words in js


def test_chat_offers_call_again_through_the_call_route_and_redraws_when_a_call_ends(client):
    js = client.get("/static/js/chat.js").text
    assert '"/call"' in js and 'reply.kind === "call"' in js
    assert "call.ended" in js


# ---- a photo in the chat, one setup path, chat styles (plan 02.1-05): pins on the served source ----------------


def test_chat_sends_a_photo_through_the_chat_upload_and_polls_the_chat_extraction(client):
    js = client.get("/static/js/chat.js").text
    assert "/api/chat/upload" in js and '"/extraction"' in js and "POLL_MS = 2500" in js
    assert 'photoInput.accept = "image/*,application/pdf"' in js and '"capture", "environment"' in js
    assert 'form.append("photo"' in js  # the multipart field the Phase 2 upload route reads
    assert "Reading your prescription" in js
    assert '"Retake photo"' not in js and 'reply.kind === "retake"' in js and 'reply.kind === "type"' in js
    assert "innerHTML" not in js and "outerHTML" not in js and "insertAdjacentHTML" not in js
    assert "img.src = photoUrl" in js  # the photo bubble is the sender's own file, never a server string


def test_setup_page_is_the_four_step_setup_not_the_old_profile_form(client):
    res = client.get("/setup")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
    html = res.text
    assert 'id="step"' in html and 'id="caregiver-pane"' not in html and 'id="phone-pane"' not in html
    for name in ("setup", "setup_step1", "setup_step2", "setup_step3", "setup_step4"):
        assert f"/static/js/{name}.js" in html
        assert client.get(f"/static/js/{name}.js").status_code == 200
    assert "/static/css/setup_steps23.css" in html
    step1 = client.get("/static/js/setup_step1.js").text  # quiet hours are an opt-in switch, not an always-on chip
    assert 'title: "Quiet hours"' in step1 and "Nadi won't call during these hours" in step1
    assert "quiet: { enabled: on }" in step1 and "quietRow.hidden = !on" in step1 and "Never call between" not in step1
    # the old form (Patient profile / Save profile, mountSetup) is gone from every served script
    old = client.get("/static/js/app.js").text
    assert "mountSetup" not in old
    assert "Save profile" not in client.get("/static/js/setup.js").text


def test_css_styles_the_chat_as_bubbles_with_big_text_and_tap_targets(client):
    css = client.get("/static/css/app.css").text
    for selector in (".chat-msg", ".chat-msg--nadi", ".chat-msg--me", ".chat-photo", ".chat-actions", ".chat-thread"):
        assert selector in css
    block = css[css.index(".chat-msg {") : css.index(".chat-msg--nadi")]
    assert "font-size: 18px" in block
    assert "min-height: 48px" in css[css.index(".chat-actions .btn") :].split("}")[0]


def test_time_travel_lives_only_in_the_collapsed_demo_controls_panel(client):
    js = client.get("/static/js/header.js").text
    assert "Demo controls" in js and "demo-controls" in js
    assert "For judges: these controls move the app clock to show the reminders. They are not part of the product." in js
    assert "panel.hidden = true" in js  # collapsed by default
    assert 'toggle.setAttribute("aria-expanded"' in js and 'toggle.setAttribute("aria-controls", "demo-controls")' in js
    # Next slot is built inside the panel (after it in the source), and the Reset link is appended to it, not to the row.
    assert js.index("demo-controls") < js.index("next-slot")
    assert "actions.append(next, reset)" in js and "row.append(label, tag, toggle)" in js
    assert "row.append(label, tag, reset, next)" not in js
    # The offset tag stays in the header row, outside the panel, and is hidden only when the clock is not shifted.
    assert js.count('tag.id = "offset-tag"') == 1
    assert "tag.hidden = !shifted" in js
    assert js.index('tag.id = "offset-tag"') < js.index("const panel = el(")
    # Same routes as before.
    assert "/api/demo/time-travel" in js and "/api/demo/reset" in js and "clock.changed" in js


def test_css_marks_the_demo_controls_as_not_product(client):
    css = client.get("/static/css/app.css").text
    block = css[css.index(".demo-controls {") :].split("}")[0]
    assert "dashed" in block and "background" in block


APP_PAGES = {"/": "alerts", "/medicines": "medicines", "/activity": "activity", "/visit-prep": "visit_prep"}


@pytest.mark.parametrize("path", list(APP_PAGES))
def test_caregiver_app_pages_have_stylesheet_and_mounts(client, path):
    res = client.get(path)
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/html")
    assert "/static/css/caregiver.css" in res.text and 'id="app"' in res.text
    assert f"/static/js/cg_{APP_PAGES[path]}.js" in res.text
    assert ('id="cg-nav"' in res.text) == (path != "/visit-prep")  # visit prep has a back link, not the tab bar
    assert ('id="cg-back"' in res.text) == (path == "/visit-prep")
    assert client.get(f"/static/js/cg_{APP_PAGES[path]}.js").status_code == 200
    assert ".innerHTML" not in client.get("/static/js/cg_common.js").text


def test_legacy_caregiver_page_is_still_served(client):
    html = client.get("/legacy").text
    assert 'id="caregiver-pane"' in html and "/static/js/app.js" in html
    assert client.get("/static/js/dashboard.js").status_code == 200


def test_call_link_buttons_keep_white_text():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "app/web/css/cg_alerts.css").read_text()
    assert ".cg a.cg-action" in css and "color: #fff" in css.split(".cg a.cg-action", 1)[1].split("}", 1)[0]


def test_static_files_are_always_revalidated(client):
    """A changed script must never be served from an old browser cache (a stale voice_io.js blanked the new phone page)."""
    for path in ("/static/js/voice_io.js", "/static/css/caregiver.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
