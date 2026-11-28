import pytest


@pytest.mark.parametrize("path", ["/", "/setup", "/dashboard"])
def test_caregiver_pages_have_both_panes(client, path):
    res = client.get(path)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert 'id="caregiver-pane"' in res.text
    assert 'id="phone-pane"' in res.text


def test_phone_page_is_phone_only(client):
    res = client.get("/phone")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert 'id="phone-pane"' in res.text
    assert 'id="caregiver-pane"' not in res.text


@pytest.mark.parametrize("path", ["/", "/setup", "/dashboard", "/phone"])
def test_every_page_has_header_and_safe_title(client, path):
    html = client.get(path).text
    assert 'id="app-header"' in html
    # Safe default before any JS runs: the title says demo mode.
    assert "<title>Nadi — demo mode</title>" in html
    assert "/static/js/app.js" in html


@pytest.mark.parametrize("name", ["app", "header", "phone", "dashboard", "setup"])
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


@pytest.mark.parametrize("name", ["phone", "probe"])
def test_hold_to_talk_cannot_open_a_second_recorder(client, name):
    js = client.get(f"/static/js/{name}.js").text
    assert "let starting = false;" in js and "let sending = false;" in js
    assert "recording || sending) return;" in js
    assert "if (starting) {" in js  # a press during a pending start reuses it
    assert "} finally {\n      starting = false;" in js
    assert "} finally {\n      sending = false;" in js
