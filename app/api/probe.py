"""Developer probe: does browser-recorded audio reach Saaras and come back as text?

The /probe page records with MediaRecorder and posts the blob here; the server
forwards it to Saaras with the developer's key, so every endpoint is off unless
NADI_ENABLE_PROBE=true (threat T-01-18). Uploads are capped at 2 MB, one process
answers at most 60 probe calls, and audio bytes are never written anywhere: the
log (data/runtime/probes/stt.jsonl) holds metadata and the transcript only.
"""

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from starlette.datastructures import UploadFile

from app.config import has_sarvam_key
from app.providers.sarvam.client import SarvamClient, SarvamError, quiet_http_logs
from app.providers.sarvam.stt import SarvamSTT
from app.voice import LANG_CODES

router = APIRouter()

_WEB = Path(__file__).resolve().parent.parent / "web"

PROBE_OFF_MESSAGE = "Probe is off. Start with NADI_ENABLE_PROBE=true."
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_BODY_BYTES = MAX_AUDIO_BYTES + 64 * 1024  # multipart framing and the small form fields
MAX_CALLS_PER_PROCESS = 60
FAMILIES = ("Chrome desktop", "Android Chrome", "iPhone Safari", "Other")
EXT_BY_MIME = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
}
FALLBACK_NOTE = "client-side 16 kHz WAV encoding"


def browser_family(user_agent: str) -> str:
    ua = user_agent or ""
    if "iPhone" in ua or "iPad" in ua:
        return "iPhone Safari"  # every iOS browser is WebKit underneath
    if "Android" in ua and "Chrome" in ua:
        return "Android Chrome"
    if "Chrome" in ua and "Edg/" not in ua and "OPR/" not in ua:
        return "Chrome desktop"
    return "Other"


def _require_probe(request: Request) -> None:
    if not request.app.state.settings.nadi_enable_probe:
        raise HTTPException(status_code=403, detail=PROBE_OFF_MESSAGE)


def _log_path(request: Request) -> Path:
    return Path(request.app.state.settings.nadi_runtime_dir) / "probes" / "stt.jsonl"


def _read_log(request: Request) -> list[dict[str, Any]]:
    path = _log_path(request)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _append_log(request: Request, record: dict[str, Any]) -> None:
    path = _log_path(request)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


@router.get("/probe", include_in_schema=False)
def probe_page() -> FileResponse:
    # The page itself is harmless; its API calls report the flag state.
    return FileResponse(_WEB / "probe.html", media_type="text/html")


@router.post("/api/probe/stt")
async def probe_stt(request: Request) -> dict[str, Any]:
    _require_probe(request)
    state = request.app.state
    calls = getattr(state, "probe_calls", 0) + 1
    state.probe_calls = calls
    if calls > MAX_CALLS_PER_PROCESS:
        raise HTTPException(status_code=429, detail="Probe call limit reached for this process; restart the app.")

    # The declared length is checked before the body is parsed, so an oversized
    # upload is refused without being buffered; h11 holds the client to it.
    declared = request.headers.get("content-length")
    if declared is None:
        raise HTTPException(status_code=411, detail="Content-Length is required.")
    try:
        declared_bytes = int(declared)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad Content-Length.") from None
    if declared_bytes > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

    form = await request.form(max_files=1, max_fields=10)
    try:
        upload = form.get("audio")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="Send the recording as multipart field 'audio'.")
        audio = await upload.read(MAX_AUDIO_BYTES + 1)
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio is larger than 2 MB.")

        full_mime = (upload.content_type or "").strip()
        mime = full_mime.split(";", 1)[0].strip().lower()
        ext = EXT_BY_MIME.get(mime)
        if ext is None:
            raise HTTPException(status_code=415, detail=f"Unsupported audio type {mime or '(none)'}.")
        lang = str(form.get("lang") or "en")
        if lang not in LANG_CODES:
            raise HTTPException(status_code=422, detail="lang must be en or hi.")
        try:
            duration_ms = max(0, int(str(form.get("duration_ms") or 0)))
        except ValueError:
            duration_ms = 0
    finally:
        await form.close()

    record: dict[str, Any] = {
        "ts": state.clock.now_iso(),
        "browser": browser_family(request.headers.get("user-agent", "")),
        "mime": mime,
        "mime_full": full_mime,
        "ext": ext,
        "bytes": len(audio),
        "duration_ms": duration_ms,
        "lang": lang,
        "status": "no_key",
        "http_status": None,
        "transcript": None,
        "latency_ms": None,
        "error": None,
    }
    settings = state.settings
    if has_sarvam_key(settings):
        quiet_http_logs()
        try:
            async with SarvamClient(
                settings.sarvam_api_key.strip(), transport=getattr(state, "stt_transport", None)
            ) as client:
                transcript = await SarvamSTT(client).transcribe(
                    audio,
                    file_name=f"rec.{ext}",
                    content_type=mime,
                    language_code=LANG_CODES[lang],
                )
            record.update(
                status="ok", http_status=200, transcript=transcript.text, latency_ms=transcript.latency_ms
            )
        except SarvamError as exc:
            record.update(status="error", http_status=exc.status, error=exc.message)
    _append_log(request, record)
    return record


@router.get("/api/probe/stt/results")
def probe_results(request: Request) -> list[dict[str, Any]]:
    _require_probe(request)
    return _read_log(request)


def _cell(value: Any) -> str:
    return "" if value is None else str(value).replace("|", "/").replace("\n", " ")


def build_report(rows: list[dict[str, Any]]) -> str:
    by_family = {family: [r for r in rows if r.get("browser") == family] for family in FAMILIES}
    lines = [
        "| Browser | MIME | Bytes | Duration ms | Status | Transcript | Latency ms |",
        "|---------|------|-------|-------------|--------|------------|-----------|",
    ]
    for family in FAMILIES:
        for r in by_family[family]:
            lines.append(
                f"| {family} | {_cell(r.get('mime_full') or r.get('mime'))} | {_cell(r.get('bytes'))} "
                f"| {_cell(r.get('duration_ms'))} | {_cell(r.get('status'))} | {_cell(r.get('transcript'))} "
                f"| {_cell(r.get('latency_ms'))} |"
            )
    lines.append("")
    for family in FAMILIES:
        tries = by_family[family]
        if not tries:
            lines.append(f"- {family}: NOT TESTED")
            continue
        worked = [r for r in tries if r.get("status") == "ok" and str(r.get("transcript") or "").strip()]
        if worked:
            lines.append(f"- {family}: GO ({len(worked)} of {len(tries)} tries returned a transcript)")
        else:
            note = ""
            if all(r.get("status") == "no_key" for r in tries):
                note = " (every try had no Sarvam key, so only the format was recorded; rerun with SARVAM_API_KEY set)"
            lines.append(f"- {family}: FALLBACK — {FALLBACK_NOTE}{note}")
    return "\n".join(lines) + "\n"


@router.get("/api/probe/stt/report.md")
def probe_report(request: Request) -> PlainTextResponse:
    _require_probe(request)
    return PlainTextResponse(build_report(_read_log(request)), media_type="text/markdown; charset=utf-8")
