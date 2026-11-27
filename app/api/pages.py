from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()

_WEB = Path(__file__).resolve().parent.parent / "web"


def _page(name: str) -> FileResponse:
    return FileResponse(_WEB / name, media_type="text/html")


# The caregiver pages share one shell; app.js picks the content from the path.
@router.get("/", include_in_schema=False)
def index() -> FileResponse:
    return _page("index.html")


@router.get("/setup", include_in_schema=False)
def setup_page() -> FileResponse:
    return _page("index.html")


@router.get("/dashboard", include_in_schema=False)
def dashboard_page() -> FileResponse:
    return _page("index.html")


# The patient's phone as its own full-screen page (used below 900 px).
@router.get("/phone", include_in_schema=False)
def phone_page() -> FileResponse:
    return _page("phone.html")
