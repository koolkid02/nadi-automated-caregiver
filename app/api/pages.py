from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()

_WEB = Path(__file__).resolve().parent.parent / "web"


def _page(name: str) -> FileResponse:
    return FileResponse(_WEB / name, media_type="text/html")


# The patient's chat is /app (patient_app.py); the old caregiver pages share one shell and app.js picks the content from the path.
# The caregiver app: four screens, each its own static page. The old caregiver shell stays at /legacy until it is removed.
@router.get("/", include_in_schema=False)
def alerts_page() -> FileResponse:
    return _page("alerts.html")


@router.get("/medicines", include_in_schema=False)
def medicines_page() -> FileResponse:
    return _page("medicines.html")


@router.get("/activity", include_in_schema=False)
def activity_page() -> FileResponse:
    return _page("activity.html")


@router.get("/visit-prep", include_in_schema=False)
def visit_prep_page() -> FileResponse:
    return _page("visit-prep.html")


@router.get("/legacy", include_in_schema=False)
def legacy_page() -> FileResponse:
    return _page("index.html")


@router.get("/caregiver", include_in_schema=False)
def caregiver_page() -> FileResponse:
    return _page("index.html")


# The caregiver setup: four steps in one page (the old profile form is gone).
@router.get("/setup", include_in_schema=False)
def setup_page() -> FileResponse:
    return _page("setup.html")


@router.get("/dashboard", include_in_schema=False)
def dashboard_page() -> FileResponse:
    return _page("index.html")


# The caregiver's SIMULATED phone for the emergency redirect (design/screens/CaregiverPhone.dc.html).
@router.get("/caregiver-phone", include_in_schema=False)
def caregiver_phone_page() -> FileResponse:
    return _page("caregiver_phone.html")


# The patient's phone as its own full-screen page (used below 900 px).
@router.get("/phone", include_in_schema=False)
def phone_page() -> FileResponse:
    return _page("phone.html")
