from fastapi import APIRouter, Request

from app.config import any_demo, app_title, overall_status, pill_label, resolve_capabilities

router = APIRouter()


@router.get("/health")
def health() -> dict:
    # Cheap on purpose: used by the Compose healthcheck; never touches Sarvam or the DB.
    return {"status": "ok"}


@router.get("/api/capabilities")
def capabilities(request: Request) -> dict:
    # Returns mode/label/detail only, never the key.
    caps = resolve_capabilities(request.app.state.settings)
    return {
        "title": app_title(caps),
        "demo": any_demo(caps),
        "status": overall_status(caps),
        "pill": pill_label(caps),
        "capabilities": {name: c.model_dump() for name, c in caps.items()},
    }
