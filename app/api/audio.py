import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.speech import cached_audio_path, committed_audio_path

router = APIRouter()

NAME_RE = re.compile(r"[0-9a-f]{16}\.mp3")
CACHE_CONTROL = "public, max-age=31536000, immutable"


@router.get("/audio/{name}", include_in_schema=False)
def get_audio(name: str, request: Request) -> FileResponse:
    # The name is matched whole against a fixed pattern before any path is built,
    # so a request can only ever select a file by its 16 hex character key.
    if not NAME_RE.fullmatch(name):
        raise HTTPException(status_code=404)
    key = name[: -len(".mp3")]
    settings = request.app.state.settings
    for path in (
        committed_audio_path(settings.nadi_data_dir, key),
        cached_audio_path(settings.nadi_runtime_dir, key),
    ):
        if path.is_file():
            return FileResponse(path, media_type="audio/mpeg", headers={"Cache-Control": CACHE_CONTROL})
    raise HTTPException(status_code=404)
