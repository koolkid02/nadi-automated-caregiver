from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()

_WEB = Path(__file__).resolve().parent.parent / "web"


@router.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(_WEB / "index.html")
