"""The photo-reading failure policy, counted attempt by attempt (plan 02-12: D-18, D-09, T-02-30, T-02-31).

run_extraction is driven with a scripted vision provider: each call raises, returns or sleeps as the script says, and
every call is counted. Nothing here touches the network or a key.
"""

import asyncio
import time

import pytest
from PIL import Image

from app.db.connection import connect
from app.providers.base import ProviderUnavailable, VisionTimeout
from app.providers.sarvam.client import SarvamError
from app.rx import store, vision_job
from app.rx.vision_job import classify_failure, run_extraction

from tests.test_photo_prep import encode
from tests.test_rx_upload import RESULTS, row_of

NO_MEDICINES = {"result": {"medicines": []}}
NO_BRAND = {"result": {"medicines": [{"brand": None}, {"brand": "  "}]}}
UNKNOWN_SHAPE = "not json at all"


class Scripted:
    """A live vision provider whose n-th call follows script[n] (the last step repeats).

    A step is an exception to raise, a response to return, or ("sleep", seconds, then) to wait first.
    """

    name = "scripted"
    live = True

    def __init__(self, *script):
        self.script = list(script)
        self.calls = 0

    async def extract(self, *, sample_id=None, image_bytes=None):
        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if isinstance(step, tuple) and step[0] == "sleep":
            await asyncio.sleep(step[1])
            step = step[2]
        if isinstance(step, BaseException):
            raise step
        return step


@pytest.fixture
def job(rx_open, rx_env):
    """(app state, make) where make(provider, **kw) stores an extracting photo, runs it and returns its row."""
    client = rx_open()
    state = client.app.state

    def make(provider, *, budget=None, rx_id="b" * 32):
        import dataclasses

        state.providers = dataclasses.replace(state.providers, vision=provider)
        dest = store.photo_path(rx_env, rx_id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(encode(Image.new("RGB", (30, 30)), "JPEG"))
        conn = connect(rx_env.db_path)
        try:
            store.create_extracting(conn, rx_id=rx_id, patient_id=1, photo_name=dest.name, now_iso=state.clock.now().isoformat())
        finally:
            conn.close()
        asyncio.run(run_extraction(state, rx_id, budget=budget))
        return row_of(rx_env, rx_id)

    return make


# -- classify_failure: the one place D-18 is decided ------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (VisionTimeout("not finished after 90s"), "timeout"),
        (TimeoutError(), "timeout"),
        (asyncio.TimeoutError(), "timeout"),
        (SarvamError(500, None, "boom"), "retry"),
        (SarvamError(0, "network_error", "ConnectError"), "retry"),
        (SarvamError(401, None, "no"), "retry"),
        (SarvamError(0, "job_failed", "failed"), "retry"),
        (SarvamError(0, "job_rejected", "rejected"), "retry"),
        (ProviderUnavailable("no"), "retry"),
        (ValueError("anything else"), "retry"),
        (None, "retry"),  # a response with nothing usable in it
    ],
)
def test_only_the_timeout_is_terminal(failure, expected):
    assert classify_failure(failure) == expected


# -- exactly one automatic retry for every non-timeout failure --------------------------------------

FAST_FAILURES = {
    "api_500": SarvamError(500, None, "boom"),
    "api_401": SarvamError(401, None, "no"),
    "api_403": SarvamError(403, None, "no"),
    "network": SarvamError(0, "network_error", "ConnectError"),
    "job_failed": SarvamError(0, "job_failed", "Document AI job failed"),
    "job_rejected": SarvamError(0, "job_rejected", "Document AI job rejected"),
    "unavailable": ProviderUnavailable("no"),
    "no_medicines": NO_MEDICINES,
    "no_brand": NO_BRAND,
    "unknown_shape": UNKNOWN_SHAPE,
}


@pytest.mark.parametrize("kind", list(FAST_FAILURES))
def test_a_failure_then_success_is_one_retry_and_confirming(job, kind):
    provider = Scripted(FAST_FAILURES[kind], RESULTS)
    row = job(provider)
    assert provider.calls == 2
    assert row["status"] == "confirming" and row["extraction_error"] is None
    assert row["session_json"] is not None


@pytest.mark.parametrize("kind", list(FAST_FAILURES))
def test_the_same_failure_twice_is_unreadable_and_never_a_third_attempt(job, kind):
    provider = Scripted(FAST_FAILURES[kind])  # the last step repeats forever: a third call would be visible
    row = job(provider)
    assert provider.calls == 2
    assert row["status"] == "failed" and row["extraction_error"] == "unreadable"


def test_different_failures_in_a_row_still_end_unreadable_after_two(job):
    provider = Scripted(SarvamError(500, None, "boom"), NO_MEDICINES)
    row = job(provider)
    assert provider.calls == 2 and row["extraction_error"] == "unreadable"


def test_a_success_on_the_first_attempt_is_not_retried(job):
    provider = Scripted(RESULTS)
    row = job(provider)
    assert provider.calls == 1 and row["status"] == "confirming"


# -- the timeout is terminal: no retry, even on the first attempt ----------------------------------


def test_a_vision_timeout_is_terminal_with_no_retry(job):
    provider = Scripted(VisionTimeout("Document AI job j not finished after 90s"), RESULTS)
    row = job(provider)
    assert provider.calls == 1
    assert row["status"] == "failed" and row["extraction_error"] == "timeout"


def test_a_timeout_on_the_retry_is_still_a_timeout(job):
    provider = Scripted(SarvamError(500, None, "boom"), VisionTimeout("not finished after 90s"))
    row = job(provider)
    assert provider.calls == 2 and row["extraction_error"] == "timeout"


def test_a_provider_slower_than_the_whole_budget_is_cut_off_and_not_retried(job):
    provider = Scripted(("sleep", 30, RESULTS), RESULTS)
    started = time.monotonic()
    row = job(provider, budget=0.3)
    assert time.monotonic() - started < 5
    assert provider.calls == 1
    assert row["extraction_error"] == "timeout"


# -- one budget for both attempts (the "second 80" case, shrunk) -----------------------------------


def test_a_fast_failure_late_in_the_budget_leaves_the_rest_for_the_retry(job):
    # Budget 1.0 s stands for 90 s: the first attempt fails at 0.4 s ("second 36"), the retry has 0.6 s and succeeds.
    provider = Scripted(("sleep", 0.4, SarvamError(500, None, "boom")), RESULTS)
    row = job(provider, budget=1.0)
    assert provider.calls == 2 and row["status"] == "confirming"


def test_the_retry_is_cut_at_the_shared_mark_and_ends_timeout(job):
    # The first attempt fails at 0.4 s of a 0.6 s budget ("second 80 of 90"); the retry would take 30 s, so it is cut at 0.6 s.
    provider = Scripted(("sleep", 0.4, SarvamError(500, None, "boom")), ("sleep", 30, RESULTS))
    started = time.monotonic()
    row = job(provider, budget=0.6)
    elapsed = time.monotonic() - started
    assert provider.calls == 2
    assert row["status"] == "failed" and row["extraction_error"] == "timeout"
    assert 0.5 < elapsed < 3, elapsed  # not the retry's own 30 s, and not cut before the shared mark


def test_a_failure_with_no_budget_left_gets_no_retry_and_is_a_timeout(job):
    provider = Scripted(("sleep", 0.35, SarvamError(500, None, "boom")), RESULTS)
    row = job(provider, budget=0.3)  # the first call is itself cut at 0.3 s
    assert provider.calls == 1 and row["extraction_error"] == "timeout"


def test_budget_already_spent_at_the_start_asks_document_ai_nothing(job, rx_env):
    provider = Scripted(RESULTS)
    row = job(provider, budget=-1)
    assert provider.calls == 0 and row["extraction_error"] == "timeout"


# -- the retry never revives or wastes work on an abandoned prescription ---------------------------


def test_an_abandoned_prescription_is_not_retried(job, rx_env):
    rx_id = "b" * 32

    class Abandoning(Scripted):
        async def extract(self, **kw):
            conn = connect(rx_env.db_path)
            try:
                conn.execute("UPDATE prescriptions SET status = 'abandoned' WHERE id = ?", (rx_id,))
                conn.commit()
            finally:
                conn.close()
            return await super().extract(**kw)

    provider = Abandoning(SarvamError(500, None, "boom"), RESULTS)
    row = job(provider, rx_id=rx_id)
    assert provider.calls == 1
    assert row["status"] == "abandoned"


# -- logs carry codes, never what Document AI said --------------------------------------------------


def test_logs_have_the_attempt_and_the_code_but_never_the_response(job, caplog):
    secret = {"result": {"medicines": [{"brand": None, "note": "PATIENT-SECRET-NAME"}]}}
    caplog.set_level("DEBUG", logger="nadi.rx.vision")
    job(Scripted(secret, secret))
    text = caplog.text
    assert "PATIENT-SECRET-NAME" not in text
    assert "attempt=1" in text and "attempt=2" in text


def test_the_policy_is_documented_as_d_18():
    assert "D-18" in (vision_job.__doc__ or "") + open(vision_job.__file__, encoding="utf-8").read()


# -- the live adapter turns Document AI outcomes into the exceptions the policy reads --------------


def _provider(rx_env, handler, monkeypatch=None, **extract_kwargs):
    import functools

    import httpx

    from app.providers.sarvam import adapters

    if monkeypatch is not None and extract_kwargs:
        monkeypatch.setattr(adapters, "run_extract", functools.partial(adapters.run_extract, **extract_kwargs))
    settings = rx_env.model_copy(update={"sarvam_api_key": "sk-test"})
    return adapters.SarvamVisionProvider(settings, transport=httpx.MockTransport(handler))


def _job_handler(status_body=None, status_code=200, submit_code=200):
    import httpx

    def handler(request):
        path = request.url.path
        if request.method == "POST":
            if submit_code != 200:
                return httpx.Response(submit_code, json={"error": {"message": "nope", "code": "x"}})
            return httpx.Response(200, json={"job_id": "job-1", "status": "pending"})
        if path.endswith("/status"):
            return httpx.Response(status_code, json=status_body or {"job_id": "job-1", "status": "pending"})
        return httpx.Response(404, json={})

    return handler


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_a_failed_or_rejected_job_raises_a_retryable_sarvam_error(rx_env, status):
    provider = _provider(rx_env, _job_handler({"job_id": "job-1", "status": status}))
    with pytest.raises(SarvamError) as caught:
        asyncio.run(provider.extract(image_bytes=b"x"))
    assert caught.value.code == f"job_{status}"
    assert classify_failure(caught.value) == "retry"


def test_document_ai_not_finishing_raises_vision_timeout(rx_env, monkeypatch):
    provider = _provider(rx_env, _job_handler(), monkeypatch, poll_seconds=0.01, timeout_seconds=0.05)
    with pytest.raises(VisionTimeout) as caught:
        asyncio.run(provider.extract(image_bytes=b"x"))
    assert "not finished" in str(caught.value)
    assert classify_failure(caught.value) == "timeout"


@pytest.mark.parametrize("code", [401, 403, 500])
def test_a_fast_api_error_raises_a_retryable_sarvam_error(rx_env, code):
    provider = _provider(rx_env, _job_handler(submit_code=code))
    with pytest.raises(SarvamError) as caught:
        asyncio.run(provider.extract(image_bytes=b"x"))
    assert caught.value.status == code
    assert classify_failure(caught.value) == "retry"


def test_an_api_error_that_merely_has_the_code_timeout_is_not_the_terminal_timeout(rx_env):
    import httpx

    def handler(request):
        return httpx.Response(504, json={"error": {"message": "gateway", "code": "timeout"}})

    provider = _provider(rx_env, handler)
    with pytest.raises(SarvamError) as caught:
        asyncio.run(provider.extract(image_bytes=b"x"))
    assert classify_failure(caught.value) == "retry"
