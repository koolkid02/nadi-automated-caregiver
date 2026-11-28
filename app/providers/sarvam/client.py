"""Minimal async HTTP client for api.sarvam.ai.

Safety rules (threat T-01-09):
- The key lives only in the client's headers; `__repr__` never shows it.
- `SarvamError` carries status, code and message only, never request headers.
- `quiet_http_logs()` keeps httpx/httpcore at WARNING so headers are not logged.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable

import httpx

SARVAM_BASE_URL = "https://api.sarvam.ai"

RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_AFTER_DEFAULT = 2.0
RETRY_AFTER_MAX = 10.0


class SarvamError(Exception):
    def __init__(self, status: int, code: str | None, message: str) -> None:
        super().__init__(f"Sarvam API error {status}: {message}")
        self.status = status
        self.code = code
        self.message = message


def quiet_http_logs() -> None:
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _error_from_response(response: httpx.Response) -> SarvamError:
    code: str | None = None
    message = response.reason_phrase or f"HTTP {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            if err.get("message"):
                message = str(err["message"])
            if err.get("code") is not None:
                code = str(err["code"])
        elif isinstance(err, str) and err:
            message = err
        elif isinstance(body.get("message"), str) and body["message"]:
            message = body["message"]
    return SarvamError(response.status_code, code, message)


def json_body(response: httpx.Response) -> Any:
    """The response's JSON, or SarvamError(bad_response) when a 2xx body is not JSON.

    A gateway or proxy can return an HTML or empty 200; that must reach callers as the
    same SarvamError every other failure uses, never as a bare ValueError.
    """
    try:
        return response.json()
    except ValueError:
        raise SarvamError(response.status_code, "bad_response", "response was not valid JSON") from None


def _retry_delay(response: httpx.Response) -> float:
    raw = response.headers.get("retry-after")
    try:
        delay = float(raw) if raw is not None else RETRY_AFTER_DEFAULT
    except ValueError:
        delay = RETRY_AFTER_DEFAULT
    return max(0.0, min(delay, RETRY_AFTER_MAX))


class SarvamClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = SARVAM_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: httpx.Timeout | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._sleep = sleep
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"api-subscription-key": api_key},
            transport=transport,
            timeout=timeout or httpx.Timeout(60.0, connect=10.0),
        )

    def __repr__(self) -> str:
        return f"SarvamClient(base_url={str(self._http.base_url)!r}, api_key=<hidden>)"

    async def __aenter__(self) -> "SarvamClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._http.aclose()

    async def request(
        self, method: str, path: str, *, retry_server_errors: bool = True, **kwargs: Any
    ) -> httpx.Response:
        """Send one request; retry once on 429 (and on 5xx unless told not to); raise SarvamError on >= 400.

        Pass retry_server_errors=False for a non-idempotent POST (the Document AI submit): a 5xx
        there may have created the job already, so a second send could bill and run it twice.
        A 429 is always safe to retry, because the request was refused before it did anything.
        """
        response = await self._send(method, path, **kwargs)
        retryable = RETRY_STATUSES if retry_server_errors else {429}
        if response.status_code in retryable:
            await self._sleep(_retry_delay(response))
            response = await self._send(method, path, **kwargs)
        if response.status_code >= 400:
            raise _error_from_response(response)
        return response

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            # Network failure: report the exception type only, never request details.
            raise SarvamError(0, "network_error", type(exc).__name__) from None
