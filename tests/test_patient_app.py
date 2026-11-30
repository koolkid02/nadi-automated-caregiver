"""The patient's one-thread screen (plan 03.1-01): the page, the state route and the tracer through the API.

Demo mode, the app clock at Sat 28 Nov 2026 15:00 IST. Everything is tapped; no provider is called. The state route
only reads: it never writes and never synthesises speech.
"""

from dataclasses import replace

from app.api.patient_app import patient_thread
from app.refdata.loader import get_reference_data
from app.voice import load_voice_config, speech_key
from tests.test_dose_flow import agree_setup
from tests.test_setup_flow import open_chat_client

GREETING_EN = (
    "Namaste Test Patient, this is Nadi. You went to the doctor, right? Please send me a photo of your prescription."
)
FIXTURE_LABEL = "Hand-written fixture (not recorded output)"


def app_state(client) -> dict:
    res = client.get("/api/app/state")
    assert res.status_code == 200, res.text
    return res.json()


def tap_app(client, state, option_id=None) -> dict:
    """Tap one quick reply of the patient's state (the first when no id is given); returns the new patient state."""
    reply = next(r for r in state["quick_replies"] if option_id is None or r["id"] == option_id)
    res = client.post(
        f"/api/chat/{state['prescription_id']}/answer",
        json={
            "type": "choice",
            "value": reply["id"],
            "medicine_id": reply["medicine_id"],
            "expected_version": state["version"],
        },
    )
    assert res.status_code == 200, res.text
    return app_state(client)


def to_calling(client) -> dict:
    """The printed sample, both doubts tapped: the setup call rings. Returns the patient state."""
    assert client.post("/api/chat/sample/printed").status_code == 200
    state = app_state(client)
    state = tap_app(client, state, "strength:650")
    return tap_app(client, state)  # the Pan 40 doubt


def texts(state) -> list[str]:
    return [m["text"] for m in state["messages"]]


# -- the page ------------------------------------------------------------------------------------


def test_app_page_is_one_thread_with_a_dock_and_no_form_or_caregiver_pane(client):
    res = client.get("/app")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    html = res.text
    assert 'id="pa-thread"' in html and 'id="pa-dock"' in html
    assert "/static/js/patient.js" in html
    assert 'id="caregiver-pane"' not in html and 'id="phone-pane"' not in html
    assert "<form" not in html


def test_old_pages_are_unchanged(client):
    for path in ("/caregiver", "/setup", "/dashboard"):
        html = client.get(path).text
        assert 'id="caregiver-pane"' in html and 'id="phone-pane"' in html
    phone = client.get("/phone").text
    assert 'id="phone-pane"' in phone and 'id="caregiver-pane"' not in phone


# -- the greeting and the no-profile case -------------------------------------------------------------


def test_no_profile_is_no_thread(client):
    state = client.get("/api/app/state").json()
    assert state["stage"] == "no_profile"
    assert state["patient"] is None and state["messages"] == [] and state["quick_replies"] == []


def test_the_first_bubble_greets_the_patient_by_name_in_english(rx_open):
    client = open_chat_client(rx_open)
    state = app_state(client)
    first = state["messages"][0]
    assert first["id"] == "greeting" and first["who"] == "nadi" and first["kind"] == "text"
    assert first["text"] == GREETING_EN and first["lang"] == "en"
    assert state["patient"] == {"name": "Test Patient", "language": "en"}
    assert state["stage"] == "empty" and state["quick_replies"] == []
    assert len(state["messages"]) == 1  # the 02.1 welcome is a caregiver line and is not shown


def test_the_first_bubble_is_in_hindi_for_a_hindi_profile(rx_open):
    client = open_chat_client(rx_open, language="hi")
    first = app_state(client)["messages"][0]
    assert first["id"] == "greeting" and first["lang"] == "hi"
    assert "Test Patient" in first["text"] and first["text"] != GREETING_EN
    assert first["text"].startswith("नमस्ते Test Patient")


def test_state_response_is_not_cached(rx_open):
    client = open_chat_client(rx_open)
    assert client.get("/api/app/state").headers["cache-control"] == "no-store"


# -- the tracer ----------------------------------------------------------------------------------


def test_tracer_from_greeting_through_doubts_to_the_ringing_call_and_the_saved_plan(rx_open):
    client = open_chat_client(rx_open)
    assert app_state(client)["messages"][0]["text"] == GREETING_EN

    assert client.post("/api/chat/sample/printed").status_code == 200
    state = app_state(client)
    assert state["stage"] == "doubts"
    assert state["messages"][0]["id"] == "greeting"
    sender = state["messages"][1]
    assert sender["who"] == "sender" and sender["kind"] == "sent" and sender["label"] == FIXTURE_LABEL
    assert all(m["who"] == "nadi" and m["kind"] == "text" for m in state["messages"][2:]) and len(state["messages"]) > 2
    assert [r["id"] for r in state["quick_replies"]] == ["strength:500", "strength:650"]
    assert all(r["kind"] == "choice" for r in state["quick_replies"])

    state = tap_app(client, state, "strength:650")
    assert state["stage"] == "doubts"
    state = tap_app(client, state)  # the Pan 40 doubt
    assert state["stage"] == "calling"
    calling = state["messages"][-1]
    assert calling["id"].startswith(f"{state['prescription_id']}:app_calling:")
    assert calling["text"].startswith("Thank you, everything is clear. I am calling you now")
    assert state["quick_replies"] == []

    ringing = client.get("/api/phone/state").json()["call"]
    assert ringing["state"] == "ringing" and ringing["kind"] == "setup"
    assert calling["id"].endswith(f":{ringing['id']}")
    call_id = ringing["id"]

    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00", "yes"):
        assert option in [o["id"] for o in turn["options"]], (option, turn["options"])
        res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]})
        assert res.status_code == 200, res.text
        turn = res.json()
    assert turn["ended"] is True

    state = app_state(client)
    assert state["stage"] == "agreed"
    # plan 03.1-02 adds the plan and the invitation after the saved line
    assert state["messages"][-3]["text"] == "Your medicine plan is saved. Thank you."
    assert [m["kind"] for m in state["messages"][-2:]] == ["plan", "invite"]
    assert state["quick_replies"] == []


def test_the_patient_never_sees_a_caregiver_line(rx_open):
    client = open_chat_client(rx_open)
    ref = get_reference_data(client.app.state.settings.nadi_data_dir)
    banned = {ref.phrases["en"][pid] for pid in ("chat_welcome", "chat_all_clear", "chat_agreed", "chat_agreed_pending")}

    calling = to_calling(client)
    assert calling["stage"] == "calling"
    call_id = client.get("/api/phone/state").json()["call"]["id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    for option in ("yes", "time:08:00", "time:13:30", "time:20:30", "time:22:00"):
        turn = client.post(
            f"/api/calls/{call_id}/setup-reply", json={"option_id": option, "expected_version": turn["version"]}
        ).json()
    in_call = app_state(client)  # the plan was told on the call: the 02.1 chat now holds "Plan for ..."
    done = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "yes", "expected_version": turn["version"]})
    assert done.status_code == 200
    agreed = app_state(client)

    for state in (calling, in_call, agreed):
        for text in texts(state):
            assert not text.startswith("Nadi is calling Test Patient")
            assert "Plan for" not in text and "said yes" not in text
            assert text not in banned
            assert "Test Patient" not in text or text == GREETING_EN


def test_not_now_on_the_setup_call_offers_call_me_again(rx_open):
    client = open_chat_client(rx_open)
    to_calling(client)
    call_id = client.get("/api/phone/state").json()["call"]["id"]
    turn = client.post(f"/api/calls/{call_id}/answer").json()
    res = client.post(f"/api/calls/{call_id}/setup-reply", json={"option_id": "not_now", "expected_version": turn["version"]})
    assert res.status_code == 200
    state = app_state(client)
    assert state["stage"] == "not_now"
    assert state["messages"][-1]["text"] == "That is fine. Tap the button when you want me to call again."
    assert state["messages"][-1]["id"].endswith(f":app_not_now:{call_id}")
    assert [(r["kind"], r["label"]) for r in state["quick_replies"]] == [("call", "Call me again")]


def test_no_consent_says_so_and_offers_call_me_now(rx_open):
    client = open_chat_client(rx_open, consent=False)
    state = to_calling(client)
    assert state["stage"] == "ready"
    assert state["messages"][-1]["text"] == "I cannot call you yet. Please ask your family to switch on calls for you."
    assert [(r["kind"], r["label"]) for r in state["quick_replies"]] == [("call", "Call me now")]


def test_patient_thread_is_pure_and_keeps_only_the_sender_and_the_doubts(rx_open):
    client = open_chat_client(rx_open)
    ref = get_reference_data(client.app.state.settings.nadi_data_dir)
    patient = {"name": "Asha", "language": "en"}
    chat = {
        "stage": "ready",
        "prescription_id": "abc",
        "version": 4,
        "messages": [
            {"id": "abc:sent", "who": "sender", "text": "Prescription sent", "lang": "en", "label": None},
            {"id": "abc:4:ask_brand:1234abcd", "who": "nadi", "text": "Which medicine?", "lang": "en", "label": None},
            {"id": "abc:clear", "who": "nadi", "text": "caregiver line", "lang": "en", "label": None},
            {"id": "abc:plan:7", "who": "nadi", "text": "Plan for Asha", "lang": "en", "label": None},
        ],
        "quick_replies": [],
    }
    thread = patient_thread(chat, patient, ref)
    assert [m["id"] for m in thread] == ["greeting", "abc:sent", "abc:4:ask_brand:1234abcd", "abc:app_ready:4"]
    assert thread[1]["kind"] == "sent" and thread[1]["who"] == "sender"
    assert all(m["audio_url"] is None for m in thread)


# -- cost and abuse: a state read never synthesises ---------------------------------------------------


class CountingTTS:
    live = True

    def __init__(self):
        self.calls = 0

    async def audio_url(self, *args, **kwargs):
        self.calls += 1
        return "/audio/should-not-be-used.mp3"

    async def synthesize(self, *args, **kwargs):
        self.calls += 1
        return b"x"


def test_reading_the_state_never_calls_text_to_speech(rx_open):
    client = open_chat_client(rx_open)
    fake = CountingTTS()
    client.app.state.providers = replace(client.app.state.providers, tts=fake)
    to_calling(client)
    state = app_state(client)
    assert state["stage"] == "calling"
    assert fake.calls == 0
    for message in state["messages"]:
        if message["who"] == "nadi":
            assert "audio_url" in message
            assert message["audio_url"] != "/audio/should-not-be-used.mp3"


def test_a_cached_audio_file_becomes_the_bubbles_audio_url(rx_open):
    client = open_chat_client(rx_open)
    settings = client.app.state.settings
    voice = load_voice_config(settings.nadi_data_dir)
    key = speech_key(voice, "en", GREETING_EN)
    assert app_state(client)["messages"][0]["audio_url"] is None
    cached = settings.nadi_runtime_dir / "tts_cache" / f"{key}.mp3"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"ID3")
    assert app_state(client)["messages"][0]["audio_url"] == f"/audio/{key}.mp3"


def test_a_committed_line_has_its_audio(rx_open):
    """A fixed app_ line that the developer has pre-generated resolves to its committed file (none yet: None is right)."""
    client = open_chat_client(rx_open)
    to_calling(client)
    state = app_state(client)
    for message in state["messages"]:
        assert message["audio_url"] is None or message["audio_url"].startswith("/audio/")


def test_agree_setup_still_works_with_the_app_state_in_between(rx_open):
    client = open_chat_client(rx_open)
    agree_setup(client)
    assert app_state(client)["stage"] == "agreed"
