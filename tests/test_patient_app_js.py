"""Pins on the patient page's served source (plan 03.1-01): no browser harness, the same style as tests/test_pages.py."""

INJECTION = ("innerHTML", "outerHTML", "insertAdjacentHTML")


def source(client, path: str) -> str:
    res = client.get(path)
    assert res.status_code == 200, path
    return res.text


def block(css: str, selector: str) -> str:
    """The declarations of the first rule whose selector is exactly `selector`."""
    start = css.index(selector + " {")
    return css[start : css.index("}", start)]


# -- patient.html ----------------------------------------------------------------------------------------


def test_patient_page_links_its_styles_and_loads_no_caregiver_script(client):
    html = source(client, "/app")
    assert "/static/css/app.css" in html and "/static/css/patient.css" in html
    assert 'name="viewport"' in html and "viewport-fit=cover" in html
    assert 'id="pa-overlay"' in html and 'id="pa-header"' in html
    for name in ("header.js", "app.js", "setup.js"):
        assert name not in html


# -- patient.js ------------------------------------------------------------------------------------------


def test_patient_js_is_text_only(client):
    js = source(client, "/static/js/patient.js")
    for prop in INJECTION:
        assert prop not in js
    assert "URL.createObjectURL" in js  # the photo bubble is the sender's own file, never a server string


def test_patient_js_draws_from_the_state_route_and_uses_the_chat_routes(client):
    js = source(client, "/static/js/patient.js")
    assert "/api/app/state" in js and "/api/chat/sample/" in js
    assert "expected_version: state.version" in js
    assert '"/api/chat/" + state.prescription_id + "/call"' in js and '/answer"' in js


def test_patient_js_sends_a_camera_photo_and_polls_the_reading(client):
    js = source(client, "/static/js/patient.js")
    assert "/api/chat/upload" in js and '"/extraction"' in js and "POLL_MS = 2500" in js
    assert 'accept = "image/*"' in js
    assert '"capture", "environment"' in js
    assert 'form.append("photo"' in js
    assert "Reading your prescription" in js
    assert "/api/rx/active" in js  # a reload picks a running reading back up


def test_patient_js_speaks_each_nadi_bubble_after_the_first_tap(client):
    js = source(client, "/static/js/patient.js")
    assert "unlockAudio" in js and "pa-hear" in js
    assert 'const SPEAKABLE_KINDS = ["text", "plan", "invite"];' in js
    assert "capture: true" in js and "once: true" in js  # nothing is spoken before the first tap anywhere


def test_patient_js_reads_the_greeting_out_only_at_the_start_of_a_conversation(client):
    """quick-confident: the greeting is redrawn as the same first message when a prescription rebuilds the thread, but it is
    spoken only while no prescription exists, and only the newest refresh draws (a stale answer must not rebuild the thread)."""
    js = source(client, "/static/js/patient.js")
    assert "function addMessage(message, quiet)" in js and "!quiet && message.who" in js
    assert "if (greeting) addMessage(greeting, rxId !== null);" in js
    assert "if (ticket !== refreshSeq) return;" in js and "load(++refreshSeq)" in js
    assert js.count("addMessage(greeting") == 1  # nothing else re-adds the greeting


def test_patient_js_is_standalone(client):
    js = source(client, "/static/js/patient.js")
    for name in ("chat.js", "phone.js", "setup.js", "header.js"):
        assert name not in js


# -- patient.css -----------------------------------------------------------------------------------------


def test_patient_css_has_big_type_and_big_tap_targets(client):
    css = source(client, "/static/css/patient.css")
    for selector in (".pa-shell", ".pa-thread", ".pa-msg", ".pa-msg--nadi", ".pa-msg--me", ".pa-dock", ".pa-chip", ".pa-hear"):
        assert selector + " {" in css, selector
    assert "font-size: 20px" in block(css, ".pa-msg")
    assert "min-height: 52px" in block(css, ".pa-chip")
    assert "min-width: 900px" in css


# -- call_overlay.js (the full-screen setup call) --------------------------------------------------------


def test_call_overlay_is_text_only_and_uses_the_existing_call_routes(client):
    js = source(client, "/static/js/call_overlay.js")
    for prop in INJECTION:
        assert prop not in js
    assert "export function mountCallOverlay" in js
    for route in ("/api/phone/state", "/answer", "/decline", "/setup-reply", "/setup-voice"):
        assert route in js
    assert "option_id: option.id" in js and "expected_version: turn.version" in js
    assert "String(turn.version)" in js  # the voice route's multipart field


def test_call_overlay_has_the_mic_the_hint_and_the_doorbell(client):
    js = source(client, "/static/js/call_overlay.js")
    assert "holdToTalk(" in js and "canRecord()" in js
    assert "Voice needs localhost or HTTPS" in js
    for event in ("call.incoming", "call.ended", "calls.reset", "visibilitychange"):
        assert event in js
    assert "Nadi is calling to set up your medicines" in js
    assert "Incoming call from Nadi" in js


def test_call_overlay_unlocks_audio_before_its_first_await(client):
    js = source(client, "/static/js/call_overlay.js")
    answer = js[js.index("async function onAnswer") : js.index("async function onDecline")]
    assert "unlockAudio();" in answer and "await" in answer
    assert answer.index("unlockAudio();") < answer.index("await")


def test_call_overlay_is_standalone_and_patient_js_mounts_it(client):
    overlay = source(client, "/static/js/call_overlay.js")
    imports = [line for line in overlay.splitlines() if line.startswith("import ")]
    assert imports and all("phone.js" not in line and "chat.js" not in line for line in imports)
    patient = source(client, "/static/js/patient.js")
    assert "mountCallOverlay(" in patient and "./call_overlay.js" in patient


def test_patient_css_styles_the_incoming_call(client):
    css = source(client, "/static/css/patient.css")
    for selector in (".pa-call", ".pa-call-btn--answer", ".pa-call-btn--decline", ".pa-call-opt", ".pa-mic"):
        assert selector + " {" in css, selector
    assert "min-height: 72px" in block(css, ".pa-call-btn")
    assert "min-height: 64px" in block(css, ".pa-call-opt")
    assert "prefers-reduced-motion" in css


# -- dose calls, summary and plan bubbles (plan 03.1-02) -------------------------------------------------


def test_call_overlay_rings_dose_calls_on_the_same_screen(client):
    js = source(client, "/static/js/call_overlay.js")
    assert '"/dose-reply"' in js and '"/dose-voice"' in js
    assert "Nadi is calling about your medicines" in js
    own = js[js.index("dose: {") :]
    own = own[own.index("own:") : own.index("]", own.index("own:"))]
    for outcome in ("taken", "not_yet", "not_eaten", "warning", "stopped"):
        assert '"' + outcome + '"' in own, outcome


def test_patient_js_draws_summary_plan_and_invite_bubbles(client):
    js = source(client, "/static/js/patient.js")
    assert "pa-msg--summary" in js and "pa-msg--plan" in js
    line = 'const SPEAKABLE_KINDS = ["text", "plan", "invite"];'
    assert line in js
    assert "summary" not in line
    for prop in INJECTION:
        assert prop not in js


def test_patient_css_styles_summary_and_plan_bubbles(client):
    css = source(client, "/static/css/patient.css")
    assert "font-size: 20px" in block(css, ".pa-msg--summary")
    assert "text-align: center" in block(css, ".pa-msg--summary")
    assert "border-left: 4px solid var(--accent)" in block(css, ".pa-msg--plan")


# -- the Demo menu (plan 03.1-02, D-08) ------------------------------------------------------------------


def test_patient_demo_js_is_text_only_and_uses_the_demo_routes(client):
    js = source(client, "/static/js/patient_demo.js")
    for prop in INJECTION:
        assert prop not in js
    assert "export function mountDemoMenu" in js
    for route in ("/api/demo/time-travel", "/api/demo/reset", "/api/clock", "/api/capabilities"):
        assert route in js, route
    assert "clock.changed" in js
    assert "aria-expanded" in js and "aria-controls" in js
    assert "panel.hidden = true" in js
    assert "Really reset?" in js
    assert "For judges: these controls move the app clock to show the reminders. They are not part of the product." in js
    for href in ('"/setup"', '"/dashboard"', '"/phone"'):
        assert href in js, href
    assert "header.js" not in js


def test_patient_js_mounts_the_demo_menu(client):
    js = source(client, "/static/js/patient.js")
    assert "mountDemoMenu(" in js and "./patient_demo.js" in js


def test_patient_css_styles_the_demo_menu(client):
    css = source(client, "/static/css/patient.css")
    for selector in (".pa-demo-toggle", ".pa-demo-panel", ".pa-toast"):
        assert selector + " {" in css, selector
    assert "dashed" in block(css, ".pa-demo-panel")


# -- the question composer (plan 03.1-03, D-07) ----------------------------------------------------------


def test_patient_js_has_the_composer(client):
    js = source(client, "/static/js/patient.js")
    for pin in (
        "/api/app/ask",
        "/api/app/ask-voice",
        "/api/app/ask-config",
        "holdToTalk(",
        "canRecord()",
        "Voice needs localhost or HTTPS",
        "pa-chip",
        "pa-msg--warning",
        "Sorry, I could not answer that. Please try again.",
        "audio_url: null",
    ):
        assert pin in js, pin
    for prop in INJECTION:
        assert prop not in js
    assert 'const SPEAKABLE_KINDS = ["text", "plan", "invite"];' in js  # answers are spoken by the composer, not queued


def test_patient_css_styles_the_composer(client):
    css = source(client, "/static/css/patient.css")
    for selector in (".pa-chip", ".pa-ask", ".pa-msg--warning", ".pa-cam", ".pa-micbtn", ".pa-bar"):
        assert selector + " {" in css, selector
    assert "min-height: 52px" in block(css, ".pa-chip")
    warning = block(css, ".pa-msg--warning")
    assert "#FCE9E7" in warning and "var(--danger)" in warning


def test_smoke_script_has_the_patient_app_block_before_the_end(client):
    from pathlib import Path

    smoke = Path("scripts/smoke.sh").read_text(encoding="utf-8")
    assert "Phase 3.1 patient app" in smoke
    assert smoke.index("Phase 3.1 patient app") < smoke.index('echo "SMOKE OK"')


# -- the chat home and the design files (quick task quick-chat-home) -----------------------------------------


def test_patient_page_header_has_nadis_avatar_and_tagline(client):
    html = source(client, "/")
    assert 'class="pa-avatar"' in html and ">N</div>" in html
    assert "Your medicine helper" in html


def test_patient_css_matches_the_chat_design(client):
    css = source(client, "/static/css/patient.css")
    assert "--accent: #0B5D56" in css and "--bg: #EFEAE0" in css and "#D6F0D0" in css
    assert "background: var(--accent)" in block(css, ".pa-header")
    assert "padding: 16px 16px 14px" in block(css, ".pa-header")
    avatar = block(css, ".pa-avatar")
    assert "width: 48px" in avatar and "height: 48px" in avatar
    assert "border-radius: 18px 18px 18px 4px" in block(css, ".pa-msg--nadi")
    assert "background: #FFFFFF" in block(css, ".pa-msg--nadi")
    assert "border-radius: 18px 18px 4px 18px" in block(css, ".pa-msg--me")
    assert "background: #D6F0D0" in block(css, ".pa-msg--me")
    assert "width: 56px" in block(css, ".pa-cam") and "height: 56px" in block(css, ".pa-cam")
    assert "height: 56px" in css[css.index(".pa-ask input {") :].split("}", 1)[0]
    mic = block(css, ".pa-micbtn")
    assert "width: 64px" in mic and "height: 64px" in mic and "background: var(--accent)" in mic
    assert '"Noto Sans"' in css and "system-ui" in css  # the system fonts are the offline fallback


def test_patient_css_matches_the_call_design(client):
    css = source(client, "/static/css/patient.css")
    assert "background: #0F2A28" in block(css, ".pa-call--ring")
    assert "padding: 96px 24px 72px" in block(css, ".pa-call--ring")
    avatar = block(css, ".pa-call-avatar")
    assert "width: 128px" in avatar and "height: 128px" in avatar
    button = block(css, ".pa-call-btn")
    assert "width: 84px" in button and "height: 84px" in button
    assert "#15803D" in block(css, ".pa-call-btn--answer") and "#C2410C" in block(css, ".pa-call-btn--decline")


def test_patient_js_has_the_composer_from_the_first_moment(client):
    js = source(client, "/static/js/patient.js")
    for pin in ("Send a photo", "Type a message", "pa-cam", "pa-micbtn", "onLabel", "createElementNS", "/api/chat/typed"):
        assert pin in js, pin
    assert "stage === \"agreed\" && askConfig && askConfig.enabled" in js  # only the plan chips wait for a saved plan
    assert 'current.stage === "doubts"' in js  # typed words at a doubt are the answer to it
    assert "fonts.googleapis.com" in js and "loadFont()" in js  # asked for, never waited for
    html = source(client, "/")
    assert "fonts.googleapis.com" not in html  # the page itself loads nothing from the network
    for prop in INJECTION:
        assert prop not in js


def test_call_overlay_draws_later_and_answer_as_round_buttons(client):
    js = source(client, "/static/js/call_overlay.js")
    assert "Nadi is calling" in js and '"Later"' in js
    assert "createElementNS" in js and "pa-call-actions" in js
    for prop in INJECTION:
        assert prop not in js


def test_holdtotalk_can_keep_an_icon_button_s_picture(client):
    js = source(client, "/static/js/voice_io.js")
    assert "onLabel" in js
