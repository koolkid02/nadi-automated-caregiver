"""FastAPI app factory.

Routers under app/api/ are auto-discovered (every module with a `router`
attribute), so adding a router never means editing this file.
"""

import importlib
import logging
import pkgutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import app.api as api_package
from app.clock import Clock
from app.config import Settings, has_sarvam_key
from app.db.connection import init_db

log = logging.getLogger("nadi")

_WEB = Path(__file__).resolve().parent / "web"


def include_api_routers(app: FastAPI) -> None:
    for module_info in sorted(pkgutil.iter_modules(api_package.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"{api_package.__name__}.{module_info.name}")
        router = getattr(module, "router", None)
        if router is not None:
            app.include_router(router)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=settings.log_level.upper())
        logging.getLogger().setLevel(settings.log_level.upper())
        # Log presence only, never the value.
        log.info("Sarvam key present: %s", "yes" if has_sarvam_key(settings) else "no")
        settings.nadi_runtime_dir.mkdir(parents=True, exist_ok=True)
        init_db(settings.db_path)
        app.state.settings = settings
        app.state.clock = Clock()
        yield

    app = FastAPI(title="Nadi", lifespan=lifespan)
    # Also set eagerly so routes work even when lifespan is not run.
    app.state.settings = settings
    app.state.clock = Clock()
    include_api_routers(app)
    app.mount("/static", StaticFiles(directory=_WEB), name="static")
    return app


app = create_app()
