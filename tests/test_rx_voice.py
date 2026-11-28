"""Hold the mic on the confirmation screen: the transcript is understood like typing, demo mode says voice needs a key,
and nothing about the recording is stored (plan 02-09, VOICE-02, VOICE-03, T-02-20, T-02-21).

A fake STT provider (or httpx.MockTransport playing Saaras) stands in for Sarvam: these tests make no live call.
"""

import dataclasses
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from app.providers.base import ProviderUnavailable
from app.providers.sarvam.adapters import SarvamSTTProvider
from app.providers.sarvam.client import SarvamError
from app.providers.sarvam.stt import Transcript

PAYLOAD = b"RIFF-distinct-voice-bytes-" * 40
AUDIO = {"audio": ("rec.webm", PAYLOAD, "audio/webm;codecs=opus")}
DEMO_LINE = "Voice isn't available in demo mode — please type or tap."
FAILED_LINE = "Sorry, I couldn't hear that. Please type or tap."


class FakeSTT:
    """Plays Saaras: returns what it is told to, remembers what it was asked."""

    name = "fake-stt"

    def __init__(self, text="", error=None):
        self.text = text
        self.error = error
        self.calls = []

    async def transcribe(self, audio, *, file_name, content_type, language_code, keyterms=None):
        self.calls.append(
            {
                "size": len(audio),
                "file_name": file_name,
                "content_type": content_type,
                "language_code": language_code,
                "keyterms": keyterms,
            }
        )
        if self.error is not None:
            raise self.error
        return Transcript(text=self.text, language_code=language_code, request_id="r1", latency_ms=1)


def use_stt(client, stt):
    client.app.state.providers = dataclasses.replace(client.app.state.providers, stt=stt)
    return stt


def start_printed(client):
    res = client.post("/api/rx/sample/printed")
    assert res.status_code == 200, res.text
    return res.json()


def post_choice(client, turn, value):
    aw = turn["awaiting"]
    res = client.post(
        f"/api/rx/{turn['prescription_id']}/answer",
        json={"type": "choice", "value": value, "medicine_id": aw["medicine_id"], "expected_version": turn["version"]},
    )
    assert res.status_code == 200, res.text
    return res.json()


def at_dolo_650_read_back(client):
    turn = post_choice(client, start_printed(client), "strength:650")
    assert turn["awaiting"]["kind"] == "confirm"
    assert turn["say"][-1]["text"].startswith("Dolo 650")
    return turn


def voice(client, turn, files=AUDIO, version=None, **kwargs):
    return client.post(
        f"/api/rx/{turn['prescription_id']}/answer-voice",
        files=files,
        data={"expected_version": str(turn["version"] if version is None else version)},
        **kwargs,
    )


def say_texts(turn):
    return [s["text"] for s in turn["say"]]


def rows(env, sql):
    conn = sqlite3.connect(env.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def files_under(root: Path):
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


# -- a transcript is understood like typing ------------------------------------------------------------------


def test_a_spoken_correction_is_read_back_and_a_spoken_haan_confirms_it(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    stt = use_stt(rx_client, FakeSTT("650 nahi, 500"))

    res = voice(rx_client, turn)
    assert res.status_code == 200, res.text
    spoken = res.json()
    assert spoken["heard"] == "650 nahi, 500" and spoken["voice"] == "ok"
    assert say_texts(spoken)[-1].startswith("Dolo 500")
    assert spoken["version"] == turn["version"] + 1
    dolo = spoken["view"]["medicines"][0]
    assert dolo["fields"]["strength"]["value"] == "500"
    assert dolo["fields"]["strength"]["source"] == "caregiver_voice"  # the answer came by voice

    # The fake heard what the server sent: this prescription's brands, English, the browser's webm.
    call = stt.calls[0]
    assert call["language_code"] == "en-IN"
    assert call["file_name"] == "rec.webm" and call["content_type"] == "audio/webm"
    assert "Dolo 650" in call["keyterms"]
    assert len(call["keyterms"]) <= 50 and all(len(term) <= 64 for term in call["keyterms"])

    stt.text = "haan"
    done = voice(rx_client, spoken).json()
    assert done["heard"] == "haan"
    confirmed = done["view"]["medicines"][0]
    assert confirmed["status"] == "confirmed" and confirmed["fields"]["strength"]["value"] == "500"


def test_a_spoken_choice_at_a_doubtful_field_resolves_it(rx_client):
    turn = start_printed(rx_client)
    assert turn["awaiting"]["field"] == "strength"
    use_stt(rx_client, FakeSTT("five hundred"))
    res = voice(rx_client, turn)
    assert res.status_code == 200, res.text
    assert res.json()["view"]["medicines"][0]["fields"]["strength"]["value"] == "500"


def test_something_not_understood_changes_nothing_and_is_not_caught(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT("asdf qwerty"))
    again = voice(rx_client, turn).json()
    assert again["voice"] == "ok" and again["heard"] == "asdf qwerty"  # it was heard, just not understood
    assert say_texts(again) == ["Sorry, I didn't catch that. Please tap or type your answer."]
    assert again["awaiting"] == turn["awaiting"]
    assert again["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"


def test_the_stt_gets_the_brands_of_this_prescription_in_the_prescription_language(rx_open):
    client = rx_open("hi")
    turn = client.post("/api/rx/sample/printed").json()
    stt = use_stt(client, FakeSTT("पाँच सौ"))
    assert voice(client, turn).status_code == 200
    assert stt.calls[0]["language_code"] == "hi-IN"
    assert {"Dolo", "Pan 40", "Combiflam"} <= set(stt.calls[0]["keyterms"])


def test_keyterms_are_this_prescriptions_brands_deduplicated_and_capped():
    from app.api.rx_voice import keyterms_for
    from app.rx.model import FieldState, Medicine, Session

    class Matcher:
        keys = ("dolo",)

        @staticmethod
        def label(key):
            return "Dolo"

    class Ctx:
        matcher = Matcher()

    def med(i, brand, matched=None, family=None, status="pending"):
        fields = {"brand": FieldState(value=brand)}
        return Medicine(
            id=f"m{i}", position=i, fields=fields, matched_brand=matched, matched_family=family, status=status
        )

    medicines = [med(1, "Dolo", "Dolo 650", "dolo"), med(2, "dolo 650", "Dolo 650", "dolo"), med(3, "x" * 65)]
    medicines.append(med(4, "Removed Brand", status="removed"))
    medicines += [med(10 + i, f"Brand{i}") for i in range(60)]
    session = Session(prescription_id="a" * 32, lang="en", source="sample", provenance_kind="recorded", medicines=medicines)
    terms = keyterms_for(session, Ctx())
    assert terms[:2] == ["Dolo 650", "Dolo"]
    assert terms.count("Dolo 650") == 1 and terms.count("Dolo") == 1
    assert len(terms) == 50 and all(len(t) <= 64 for t in terms)
    assert "Removed Brand" not in terms and "x" * 65 not in terms


def test_the_live_saaras_request_carries_the_brands_as_one_json_field(rx_client, rx_env):
    """The real adapter over httpx.MockTransport: saaras:v4, codemix, keyterms as ONE JSON array field."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json={"request_id": "r", "transcript": "haan", "language_code": "en-IN"})

    live = rx_env.model_copy(update={"sarvam_api_key": "sk-test"})
    use_stt(rx_client, SarvamSTTProvider(live, transport=httpx.MockTransport(handler)))
    turn = at_dolo_650_read_back(rx_client)
    res = voice(rx_client, turn)
    assert res.status_code == 200, res.text
    assert res.json()["heard"] == "haan"
    body = seen["body"].decode("utf-8", "replace")
    assert 'name="model"\r\n\r\nsaaras:v4' in body and 'name="mode"\r\n\r\ncodemix' in body
    keyterms = body.split('name="keyterms"\r\n\r\n', 1)[1].split("\r\n", 1)[0]
    assert "Dolo 650" in json.loads(keyterms)
    assert "keyterm\"" not in body and "hotwords" not in body


# -- demo mode and failures: nothing is invented, nothing changes -----------------------------------------------


def test_demo_mode_says_voice_needs_a_key_and_changes_nothing(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    assert rx_client.app.state.providers.stt.name == "none"  # demo: no key
    res = voice(rx_client, turn)
    assert res.status_code == 200, res.text
    out = res.json()
    assert say_texts(out) == [DEMO_LINE]
    assert out["voice"] == "demo" and out["heard"] is None
    assert out["awaiting"] == turn["awaiting"] and out["version"] == turn["version"]
    assert out["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"
    # The stored state is untouched: the same version still takes a tapped answer.
    again = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert again["version"] == turn["version"] and again["awaiting"] == turn["awaiting"]
    tap = post_choice(rx_client, turn, "correct")
    assert tap["view"]["medicines"][0]["status"] == "confirmed"


@pytest.mark.parametrize("text", ["", "   \n"])
def test_an_empty_transcript_counts_as_nothing_heard(rx_client, text):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT(text))
    out = voice(rx_client, turn).json()
    assert say_texts(out) == [FAILED_LINE] and out["voice"] == "failed" and out["heard"] is None
    assert out["awaiting"] == turn["awaiting"] and out["version"] == turn["version"]


@pytest.mark.parametrize("error", [SarvamError(503, "x", "down"), ProviderUnavailable("no key")])
def test_a_speech_provider_failure_is_never_fatal(rx_client, error):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT(error=error))
    out = voice(rx_client, turn).json()
    assert say_texts(out) == [FAILED_LINE] and out["voice"] == "failed"
    assert out["awaiting"] == turn["awaiting"] and out["version"] == turn["version"]


def test_a_transcript_too_long_to_be_an_answer_is_not_acted_on(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT("haan " * 60))  # 300 characters
    out = voice(rx_client, turn).json()
    assert out["voice"] == "failed" and out["awaiting"] == turn["awaiting"]
    assert out["view"]["medicines"][0]["status"] == "pending"


# -- the request is checked before it is trusted ----------------------------------------------------------------


def test_audio_over_the_cap_is_413_and_the_stt_is_never_called(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    stt = use_stt(rx_client, FakeSTT("haan"))
    big = {"audio": ("rec.webm", b"\0" * (3 * 1024 * 1024), "audio/webm")}
    assert voice(rx_client, turn, files=big).status_code == 413
    assert stt.calls == []


def test_a_body_without_content_length_is_411(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    stt = use_stt(rx_client, FakeSTT("haan"))

    def chunks():
        yield b"--x\r\n"

    res = rx_client.post(
        f"/api/rx/{turn['prescription_id']}/answer-voice",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert res.status_code == 411
    assert stt.calls == []


def test_an_unsupported_audio_type_is_415_and_a_missing_part_is_422(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    stt = use_stt(rx_client, FakeSTT("haan"))
    assert voice(rx_client, turn, files={"audio": ("rec.txt", b"hello", "text/plain")}).status_code == 415
    assert voice(rx_client, turn, files={"other": ("rec.webm", PAYLOAD, "audio/webm")}).status_code == 422
    no_version = rx_client.post(f"/api/rx/{turn['prescription_id']}/answer-voice", files=AUDIO)
    assert no_version.status_code == 422
    assert stt.calls == []


def test_a_confirmed_prescription_never_reads_the_audio(rx_client, rx_walk):
    summary = rx_walk(rx_client, start_printed(rx_client))
    done = rx_client.post(f"/api/rx/{summary['prescription_id']}/confirm", json={"expected_version": summary["version"]})
    assert done.status_code == 200
    stt = use_stt(rx_client, FakeSTT("haan"))
    assert voice(rx_client, summary).status_code == 409
    assert stt.calls == []


def test_a_stale_screen_is_409_and_an_unknown_prescription_is_404(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT("haan"))
    assert voice(rx_client, turn, version=turn["version"] - 1).status_code == 409
    assert rx_client.post("/api/rx/" + "f" * 32 + "/answer-voice", files=AUDIO, data={"expected_version": "0"}).status_code == 404
    assert rx_client.post("/api/rx/not-an-id/answer-voice", files=AUDIO, data={"expected_version": "0"}).status_code == 404


# -- nothing about the recording is stored ------------------------------------------------------------------------


def test_neither_the_audio_nor_the_transcript_is_stored(rx_client, rx_env):
    turn = at_dolo_650_read_back(rx_client)
    use_stt(rx_client, FakeSTT("650 nahi, 500 chahiye bilkul"))
    spoken = voice(rx_client, turn).json()
    assert spoken["heard"] == "650 nahi, 500 chahiye bilkul"

    # No audio file anywhere under the runtime dir, and the payload bytes are in no file at all.
    for path in files_under(rx_env.nadi_runtime_dir):
        assert PAYLOAD[:24] not in path.read_bytes(), path
        assert path.suffix not in {".webm", ".ogg", ".m4a", ".wav"}, path
    # The transcript is in no table: not the prescriptions row, and not anywhere else in the database.
    for row in rows(rx_env, "SELECT * FROM prescriptions"):
        assert "chahiye" not in " ".join(str(value) for value in row)
    dump = "\n".join(
        "\n".join(str(tuple(row)) for row in rows(rx_env, f'SELECT * FROM "{table["name"]}"'))
        for table in rows(rx_env, "SELECT name FROM sqlite_master WHERE type = 'table'")
    )
    assert "chahiye" not in dump and "650 nahi" not in dump


# -- the read-back language switch (Task 2, CONF-01) ---------------------------------------------------------------


def set_lang(client, turn, lang, version=None):
    return client.post(
        f"/api/rx/{turn['prescription_id']}/language",
        json={"lang": lang, "expected_version": turn["version"] if version is None else version},
    )


def has_devanagari(text):
    return any("ऀ" <= ch <= "ॿ" for ch in text)


def labels(turn):
    return {o["id"]: o["label"] for o in turn["awaiting"]["options"]}


def test_switching_to_hindi_re_speaks_the_question_and_later_turns_stay_hindi(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    assert not has_devanagari(" ".join(say_texts(turn)))

    res = set_lang(rx_client, turn, "hi")
    assert res.status_code == 200, res.text
    hindi = res.json()
    assert hindi["lang"] == "hi" and hindi["version"] == turn["version"] + 1
    assert hindi["say"] and all(s["lang"] == "hi" and has_devanagari(s["text"]) for s in hindi["say"])
    assert hindi["awaiting"]["kind"] == "confirm" and hindi["awaiting"]["medicine_id"] == turn["awaiting"]["medicine_id"]
    assert labels(hindi)["correct"] == "सही है" and labels(hindi)["change"] == "बदलें"  # the buttons follow too
    assert hindi["view"]["medicines"][0]["fields"]["strength"]["value"] == "650"  # nothing was answered

    # The patient's profile language is unchanged: the switch is for this prescription only.
    assert rx_client.get("/api/patient").json()["patient"]["language"] == "en"

    # A reload and the next question stay Hindi.
    assert rx_client.get(f"/api/rx/{turn['prescription_id']}").json()["lang"] == "hi"
    nxt = post_choice(rx_client, hindi, "correct")
    assert nxt["lang"] == "hi" and all(s["lang"] == "hi" for s in nxt["say"])


def test_switching_back_to_english_relabels_every_kind_of_choice(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    change = post_choice(rx_client, turn, "change")
    assert change["awaiting"]["kind"] == "change_field" and labels(change)["brand"] == "Medicine"
    hindi = set_lang(rx_client, change, "hi").json()
    assert hindi["awaiting"]["kind"] == "change_field"
    assert labels(hindi)["brand"] == "दवा" and labels(hindi)["food"] == "खाना"
    english = set_lang(rx_client, hindi, "en").json()
    assert english["lang"] == "en" and not has_devanagari(" ".join(say_texts(english)))
    assert labels(english) == labels(change)

    # A field question chosen through "change": the option labels re-render in each language.
    food = post_choice(rx_client, english, "food")
    assert food["awaiting"]["field"] == "food" and labels(food)["food:AC"] == "before food"
    food_hi = set_lang(rx_client, food, "hi").json()
    assert labels(food_hi)["food:AC"] == "खाने से पहले" and labels(food_hi)["food:PC"] == "खाने के बाद"
    assert has_devanagari(food_hi["say"][0]["text"])
    food_en = set_lang(rx_client, food_hi, "en").json()
    assert labels(food_en) == labels(food)


def test_switching_at_a_doubtful_field_and_at_the_summary(rx_client, rx_walk):
    first = start_printed(rx_client)
    assert first["awaiting"]["kind"] == "field" and first["awaiting"]["field"] == "strength"
    hindi = set_lang(rx_client, first, "hi").json()
    assert hindi["awaiting"]["kind"] == "field" and hindi["awaiting"]["field"] == "strength"
    assert [o["id"] for o in hindi["awaiting"]["options"]] == [o["id"] for o in first["awaiting"]["options"]]
    assert all(has_devanagari(s["text"]) for s in hindi["say"])

    summary = rx_walk(rx_client, hindi)
    in_english = set_lang(rx_client, summary, "en").json()
    assert in_english["awaiting"]["kind"] == "summary" and in_english["lang"] == "en"
    assert all(s["lang"] == "en" for s in in_english["say"])
    assert in_english["view"]["summary"] is not None


def test_after_switching_the_stt_is_asked_for_hindi(rx_client):
    turn = at_dolo_650_read_back(rx_client)
    hindi = set_lang(rx_client, turn, "hi").json()
    stt = use_stt(rx_client, FakeSTT("हाँ"))
    out = voice(rx_client, hindi)
    assert out.status_code == 200, out.text
    assert stt.calls[0]["language_code"] == "hi-IN"
    assert out.json()["view"]["medicines"][0]["status"] == "confirmed"  # the Hindi "haan" is a yes


def test_the_switch_is_checked_like_every_other_write(rx_client, rx_walk):
    turn = at_dolo_650_read_back(rx_client)
    bad = set_lang(rx_client, turn, "ta")
    assert bad.status_code == 422
    assert set_lang(rx_client, turn, "").status_code == 422
    assert set_lang(rx_client, turn, "hi", version=turn["version"] - 1).status_code == 409
    nothing = rx_client.get(f"/api/rx/{turn['prescription_id']}").json()
    assert nothing["lang"] == "en" and nothing["version"] == turn["version"]  # refused writes changed nothing
    extra = rx_client.post(
        f"/api/rx/{turn['prescription_id']}/language",
        json={"lang": "hi", "expected_version": turn["version"], "profile": "hi"},
    )
    assert extra.status_code == 422
    assert rx_client.post("/api/rx/" + "f" * 32 + "/language", json={"lang": "hi", "expected_version": 0}).status_code == 404
    assert rx_client.post("/api/rx/nope/language", json={"lang": "hi", "expected_version": 0}).status_code == 404

    summary = rx_walk(rx_client, turn)
    done = rx_client.post(f"/api/rx/{summary['prescription_id']}/confirm", json={"expected_version": summary["version"]})
    assert done.status_code == 200
    assert set_lang(rx_client, summary, "hi").status_code == 409
