"""Sarvam Document AI `parse` job (text out) as an optional OCR engine, behind SARVAM_API_KEY.

Reuses the job helpers of app.providers.sarvam.docai (submit, poll, fetch). Only the text is used: the
deterministic parser does the understanding. The result shape of `parse` was documented but never
verified against the live API in this repo, so this engine collects every markdown/text string it
can find in the JSON and reports a line per text row (no boxes, no per-line score: conf is fixed at 0.8).
UNVERIFIED LIVE; tests use a fake transport.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from app.providers.sarvam.client import SarvamClient, SarvamError, json_body
from app.providers.sarvam.docai import fetch_results, wait_for_job
from app.rx.ocr.base import Line, OcrEngine, OcrResult, OcrUnavailable, is_pdf

PARSE_PATH = "/doc-ai/v1/job/parse"
_TEXT_KEYS = ("markdown", "md", "text", "content", "output")


def collect_text(node: Any) -> list[str]:
    """Every markdown/text string under the usual keys, in document order."""
    out: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _TEXT_KEYS and isinstance(value, str):
                out.append(value)
            else:
                out.extend(collect_text(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(collect_text(item))
    return out


def lines_from_text(text: str) -> list[Line]:
    rows: list[Line] = []
    for raw in text.splitlines():
        cleaned = raw.strip().lstrip("#").strip()
        if cleaned and set(cleaned) - set("|-: "):
            rows.append(Line(cleaned.strip("| ").replace(" | ", "  "), None, 0.8))
    return rows


class SarvamParseEngine(OcrEngine):
    name = "sarvam_parse"

    def __init__(self, api_key: str | None = None, *, transport: Any = None, poll_seconds: float = 2.5) -> None:
        self._key = (api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")).strip()
        self._transport = transport
        self._poll = poll_seconds

    def available(self) -> tuple[bool, str]:
        return (True, "") if self._key else (False, "no SARVAM_API_KEY")

    def read(self, data: bytes) -> OcrResult:
        ok, why = self.available()
        if not ok:
            raise OcrUnavailable(why)
        started = time.perf_counter()
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._run(data, started))
        raise OcrUnavailable("call aread() from async code")

    async def aread(self, data: bytes) -> OcrResult:
        return await self._run(data, time.perf_counter())

    async def _run(self, data: bytes, started: float) -> OcrResult:
        name, ctype = ("rx.pdf", "application/pdf") if is_pdf(data) else ("rx.jpg", "image/jpeg")
        try:
            async with SarvamClient(self._key, transport=self._transport) as client:
                response = await client.request(
                    "POST",
                    PARSE_PATH,
                    retry_server_errors=False,
                    files={"file": (name, data, ctype)},
                    data={"output_format": "md", "language": "en-IN"},
                )
                body = json_body(response)
                job_id = body.get("job_id") if isinstance(body, dict) else None
                if not job_id:
                    raise OcrUnavailable("parse submit returned no job_id")
                status = await wait_for_job(client, str(job_id), poll_seconds=self._poll)
                if str(status.get("status", "")).lower() not in ("completed", "partially_completed"):
                    raise OcrUnavailable(f"parse job ended as {status.get('status')}")
                results = await fetch_results(client, str(job_id))
        except SarvamError as exc:
            raise OcrUnavailable(f"sarvam parse failed: {exc.code or exc.status}") from exc
        lines = [row for text in collect_text(results) for row in lines_from_text(text)]
        return OcrResult(lines, self.name, int((time.perf_counter() - started) * 1000), "document AI parse (unverified live)")
