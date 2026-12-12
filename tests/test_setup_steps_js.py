"""Steps 2 and 3 of the caregiver setup, pinned on the served source: how they register, which routes they use, no raw HTML."""

import pytest


def source(client, path):
    res = client.get(path)
    assert res.status_code == 200
    return res.text


@pytest.mark.parametrize("name,step", [("setup_step2", "step2"), ("setup_step3", "step3")])
def test_step_modules_register_mount_and_validate_and_never_use_raw_html(client, name, step):
    js = source(client, f"/static/js/{name}.js")
    assert f"NS.{step} = {{" in js and "mount(container, ctx)" in js and "validate()" in js
    assert "window.NadiSetup = window.NadiSetup || {}" in js
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert banned not in js
    assert 'from "./cg_common.js"' in js


def test_step2_uses_the_upload_extraction_and_typed_routes(client):
    js = source(client, "/static/js/setup_step2.js")
    for route in ("/api/rx/upload", "/extraction", "/type-instead", "/api/setup/typed", "/api/rx/sample/", "/api/samples"):
        assert route in js, route
    assert 'form.append("photo", file)' in js and 'capture: "environment"' in js
    for word in ("Take photo", "Upload", "Check this", "Clear", "Type medicines instead", "Nadi only reads. It does not decide doses."):
        assert word in js, word
    assert "Tamil" not in js and "Kannada" not in js and "Telugu" not in js


def test_step3_is_one_tap_first_review_with_no_microphone(client):
    js = source(client, "/static/js/setup_step3.js")
    for route in ("/review", "/review-save", "/read", "/api/setup/stock"):
        assert route in js, route
    # Caregiver confirm is tap-first: no recorder, no hold-to-talk, no voice answer route on this screen.
    for banned in ("recorder.js", "holdToTalk", "Hold to talk", "answer-voice", "canRecord", "getUserMedia"):
        assert banned not in js, banned
    assert 'from "./voice_io.js"' in js and "speak(" in js  # only the optional read-aloud
    for word in (
        "Read it to me", "Yes, that's right", "Change", "Keep without reminder", "Remove", "Save the schedule",
        "Printed:", "Check this", "Clear", "need a check", "Photo not shown",
        "Not scheduled: Nadi won't call for this. Ask the doctor or pharmacist.",
        "Nadi will call at the times from step 1 for the medicines marked Clear.",
        "How many tablets does she have?", "Next: family rules",
    ):
        assert word in js, word
    # The old claims are gone.
    for old in ("Nadi reads each one aloud", "Nadi will ring for these at your meal times", "Edit by typing", "Hear again"):
        assert old not in js, old
    assert "Tamil" not in js and "Kannada" not in js


def test_step3_titles_and_step2_next_button_use_the_tap_first_copy(client):
    setup = source(client, "/static/js/setup.js")
    assert "Check each medicine" in setup and "Tap anything that looks wrong. Nothing is final until you save." in setup
    assert "Nadi reads each one aloud" not in setup
    assert "Next: check each medicine" in source(client, "/static/js/setup_step2.js")


def test_setup_page_loads_the_steps_and_their_styles(client):
    html = source(client, "/setup")
    assert "/static/css/setup_steps23.css" in html
    css = source(client, "/static/css/setup_steps23.css")
    assert "--cg-tap" in css and ".setup-review" in css and ".setup-lightbox" in css
