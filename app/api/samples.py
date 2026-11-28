"""Sample prescriptions: the tiles, one recorded view each, and the photo.

Every route checks the id against the allowlist in app.samples before any path
is built (threat T-01-24); nothing is ever returned for an unknown id.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.config import resolve_capabilities
from app.samples import (
    SampleView,
    UnknownSampleError,
    image_path,
    list_samples,
    load_fixture,
    normalize_fixture,
    sample_label,
)

router = APIRouter()

MISSING_MESSAGE = "Recorded output not available yet — run the Document AI probe"
NOTE_DEMO = "Demo mode: sample prescriptions only"
NOTE_LIVE = "Live mode: upload your own prescription photo above, or pick a sample (samples use their stored fixtures)"
UNREADABLE_MESSAGE = "The recorded fixture file could not be read"


def _data_dir(request: Request):
    return request.app.state.settings.nadi_data_dir


def _unknown() -> HTTPException:
    return HTTPException(status_code=404, detail="unknown sample")


@router.get("/api/samples")
def samples_list(request: Request) -> dict[str, Any]:
    vision_live = resolve_capabilities(request.app.state.settings)["vision"].mode == "live"
    return {
        "samples": [tile.model_dump() for tile in list_samples(_data_dir(request))],
        "note": NOTE_LIVE if vision_live else NOTE_DEMO,
    }


@router.get("/api/samples/{sample_id}")
def sample_detail(sample_id: str, request: Request) -> SampleView:
    data_dir = _data_dir(request)
    try:
        label = sample_label(sample_id)
        fixture = load_fixture(data_dir, sample_id)
    except UnknownSampleError:
        raise _unknown() from None
    except ValueError:
        return SampleView(
            sample_id=sample_id, label=label, status="error", message=UNREADABLE_MESSAGE, provenance=None, medicines=[]
        )
    if fixture is None:
        return SampleView(
            sample_id=sample_id, label=label, status="missing", message=MISSING_MESSAGE, provenance=None, medicines=[]
        )
    return normalize_fixture(fixture, sample_id)


@router.get("/api/samples/{sample_id}/image")
def sample_image(sample_id: str, request: Request) -> FileResponse:
    try:
        path = image_path(_data_dir(request), sample_id)
    except UnknownSampleError:
        raise _unknown() from None
    if not path.is_file():
        raise HTTPException(status_code=404, detail="photo not added yet")
    return FileResponse(path, media_type="image/jpeg")
