"""build_providers is the only place that picks live or demo adapters (D-04, T-01-28)."""

import asyncio
from datetime import datetime

import pytest

from app.calls.bus import EventBus
from app.calls.orchestrator import tick
from app.clock import IST
from app.config import Settings, resolve_capabilities
from app.db.connection import connect, init_db
from app.db.repo import upsert_patient
from app.providers.base import Providers, ProviderUnavailable
from app.providers.registry import build_providers
from app.refdata.loader import get_reference_data

LUNCH = datetime(2026, 11, 28, 13, 30, 1, tzinfo=IST)


def _settings(tmp_path, key):
    return Settings(nadi_runtime_dir=tmp_path / "runtime", sarvam_api_key=key, nadi_scheduler_enabled=False)


def _names(providers):
    return (
        providers.vision.name,
        providers.stt.name,
        providers.tts.name,
        providers.llm.name,
        providers.telephony.name,
    )


def test_empty_key_builds_the_demo_adapters(tmp_path):
    providers = build_providers(_settings(tmp_path, ""), EventBus())
    assert _names(providers) == ("recorded", "none", "committed-audio", "null", "browser")


def test_a_placeholder_key_is_still_demo(tmp_path):
    providers = build_providers(_settings(tmp_path, "changeme"), EventBus())
    assert _names(providers)[:3] == ("recorded", "none", "committed-audio")


def test_a_key_builds_the_sarvam_adapters(tmp_path):
    providers = build_providers(_settings(tmp_path, "sk-test"), EventBus())
    assert _names(providers) == ("sarvam-docai", "sarvam-saaras", "sarvam-bulbul", "scrubbed:sarvam-105b", "browser")


LIVE_NAMES = {
    "vision": "sarvam-docai",
    "stt": "sarvam-saaras",
    "tts": "sarvam-bulbul",
    "llm": "scrubbed:sarvam-105b",
}


@pytest.mark.parametrize("key", ["", "sk-test"])
def test_the_registry_agrees_with_the_capabilities_endpoint(tmp_path, key):
    # For every capability that has a live path, the pill and the adapter must agree.
    settings = _settings(tmp_path, key)
    providers = build_providers(settings, EventBus())
    caps = resolve_capabilities(settings)
    for capability, live_name in LIVE_NAMES.items():
        is_live = getattr(providers, capability).name == live_name
        assert (caps[capability].mode == "live") == is_live, capability


def test_vision_reports_live_with_a_key_and_demo_without(tmp_path):
    # Plan 02-12 wired the upload route to the Document AI adapter (flipping the WR-03 pin), so the pill agrees with it.
    keyed = _settings(tmp_path, "sk-test")
    assert resolve_capabilities(keyed)["vision"].mode == "live"
    providers = build_providers(keyed, EventBus())
    assert providers.vision.name == "sarvam-docai" and providers.vision.live is True
    bare = _settings(tmp_path, "")
    assert resolve_capabilities(bare)["vision"].mode == "demo"
    assert build_providers(bare, EventBus()).vision.live is False


def test_the_live_llm_is_always_the_scrubbed_sarvam_adapter(tmp_path):
    # SAFE-02, T-02-25: build_providers is the only place that builds the live LLM and it always wraps it.
    from app.privacy import ScrubbedLLM
    from app.providers.sarvam.llm import SarvamLLM

    providers = build_providers(_settings(tmp_path, "sk-test"), EventBus())
    assert isinstance(providers.llm, ScrubbedLLM)
    assert isinstance(providers.llm.inner, SarvamLLM)
    assert providers.llm.live is True
    assert resolve_capabilities(_settings(tmp_path, "sk-test"))["llm"].mode == "live"


def test_without_a_key_the_llm_is_the_null_stub(tmp_path):
    providers = build_providers(_settings(tmp_path, ""), EventBus())
    assert providers.llm.name == "null" and providers.llm.live is False
    with pytest.raises(ProviderUnavailable):
        asyncio.run(providers.llm.classify_json(system="s", text="t", schema={}))


def test_demo_stt_never_transcribes(tmp_path):
    providers = build_providers(_settings(tmp_path, ""), EventBus())
    result = asyncio.run(
        providers.stt.transcribe(b"x", file_name="rec.webm", content_type="audio/webm", language_code="en-IN")
    )
    assert result is None


def test_browser_phone_publishes_call_incoming():
    from app.providers.demo import BrowserPhone

    bus = EventBus()
    queue = bus.subscribe()
    asyncio.run(BrowserPhone(bus).place_call(call_id=7, kind="test", language="hi", slot_label="lunch"))
    event = queue.get_nowait()
    assert event["type"] == "call.incoming"
    assert event["data"] == {"call_id": 7, "kind": "test", "language": "hi", "slot_label": "lunch"}


# -- tick routes the ring through the telephony provider -----------------------


class FakePhone:
    name = "fake-phone"

    def __init__(self):
        self.calls = []

    async def place_call(self, **kwargs):
        self.calls.append(kwargs)


class FakeTTS:
    name = "fake-tts"

    def __init__(self, live):
        self.live = live
        self.asked = []

    async def audio_url(self, text, lang):
        self.asked.append((text, lang))
        return None


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "tick.sqlite3"
    init_db(path)
    conn = connect(path)
    try:
        upsert_patient(
            conn,
            {
                "name": "Kamla Devi",
                "phone": "+919876543210",
                "language": "hi",
                "caregiver_name": "Asha Rao",
                "caregiver_phone": "+919123456780",
                "breakfast": "08:00",
                "lunch": "13:30",
                "dinner": "20:30",
                "bedtime": "22:00",
                "consent_calls": True,
                "consent_caregiver_view": False,
                "consent_text_version": "test",
            },
            "2026-11-28T00:00:00+00:00",
        )
    finally:
        conn.close()
    return path


def _providers(phone, tts):
    base = build_providers(Settings(sarvam_api_key=""), EventBus())
    return Providers(vision=base.vision, stt=base.stt, tts=tts, llm=base.llm, telephony=phone)


def _run(db_path, bus, providers, ref):
    async def go():
        result = await tick(db_path=db_path, bus=bus, now=LUNCH, providers=providers, ref=ref)
        await asyncio.sleep(0)  # let a prefetch task run
        await asyncio.sleep(0)
        return result

    return asyncio.run(go())


def test_tick_rings_through_the_telephony_provider(db_path):
    bus = EventBus()
    queue = bus.subscribe()
    phone, tts = FakePhone(), FakeTTS(live=False)
    result = _run(db_path, bus, _providers(phone, tts), get_reference_data("data"))
    assert result.rang is True
    assert phone.calls == [{"call_id": result.call_id, "kind": "test", "language": "hi", "slot_label": "lunch"}]
    assert queue.empty()  # the provider, not tick, announces the call
    assert tts.asked == []  # a non-live TTS is never prefetched


def test_tick_prefetches_the_opening_line_only_for_a_live_tts(db_path):
    phone, tts = FakePhone(), FakeTTS(live=True)
    ref = get_reference_data("data")
    _run(db_path, EventBus(), _providers(phone, tts), ref)
    assert tts.asked == [(ref.phrases["hi"]["test_call"], "hi")]
