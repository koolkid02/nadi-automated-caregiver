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
    assert 'const SPEAKABLE_KINDS = ["text"];' in js
    assert "capture: true" in js and "once: true" in js  # nothing is spoken before the first tap anywhere


def test_patient_js_is_standalone(client):
    js = source(client, "/static/js/patient.js")
    for name in ("chat.js", "phone.js", "setup.js", "header.js"):
        assert name not in js


# -- patient.css -----------------------------------------------------------------------------------------


def test_patient_css_has_big_type_and_big_tap_targets(client):
    css = source(client, "/static/css/patient.css")
    for selector in (".pa-shell", ".pa-thread", ".pa-msg", ".pa-msg--nadi", ".pa-msg--me", ".pa-dock", ".pa-btn", ".pa-hear"):
        assert selector + " {" in css, selector
    assert "font-size: 22px" in block(css, ".pa-msg")
    assert "min-height: 64px" in block(css, ".pa-btn")
    assert "min-width: 900px" in css
