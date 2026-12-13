"""FastAPI app factory.

Routers under app/api/ are auto-discovered (every module with a `router`
attribute), so adding a router never means editing this file.
"""

import asyncio
import importlib
import logging
import os
import pkgutil
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import app.api as api_package
from app import debug_trace
from app.calls.bus import EventBus
from app.calls.orchestrator import tick
from app.clock import Clock
from app.config import Settings, has_sarvam_key
from app.demo_seed import seed_demo
from app.db.connection import connect, init_db
from app.providers.registry import build_providers, log_providers
from app.refdata.loader import get_reference_data
from app.rx import store as rx_store
from app.security import HostOriginGuard

log = logging.getLogger("nadi")


class RevalidatingStaticFiles(StaticFiles):
    """Static files the browser must revalidate on every load, so a changed script is never served from an old cache."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


_WEB = Path(__file__).resolve().parent / "web"

SWEEP_EVERY = timedelta(minutes=15)  # how often the running app deletes photo copies nobody needs (app clock time)


def include_api_routers(app: FastAPI) -> None:
    for module_info in sorted(pkgutil.iter_modules(api_package.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"{api_package.__name__}.{module_info.name}")
        router = getattr(module, "router", None)
        if router is not None:
            app.include_router(router)


def build_scheduler(app: FastAPI, settings: Settings) -> AsyncIOScheduler:
    """The one and only scheduler job: the heartbeat that calls the same tick() as time travel.

    The heartbeat also carries the low-frequency photo sweep (WR-04): no second job and no extra worker.
    """

    async def tick_job() -> None:
        try:
            await tick(
                db_path=settings.db_path,
                bus=app.state.bus,
                now=app.state.clock.now(),
                providers=app.state.providers,
                ref=getattr(app.state, "ref", None),
            )
        except Exception:  # a failed tick must never stop the heartbeat
            log.exception("tick failed")
        await maybe_sweep(app, settings)

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        tick_job,
        IntervalTrigger(seconds=5),
        id="tick",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=5,
        replace_existing=True,
    )
    return scheduler


def run_janitor(app: FastAPI, settings: Settings) -> None:
    """Startup clean-up of prescriptions and their photo copies. Never blocks the app from starting."""
    try:
        conn = connect(settings.db_path)
        try:
            rx_store.janitor(conn, settings, app.state.clock.now())
        finally:
            conn.close()
    except Exception:
        log.exception("prescription janitor failed")


def run_demo_seed(app: FastAPI, settings: Settings) -> None:
    """Demo mode only (no Sarvam key, NADI_SEED_DEMO not "0"): fill the demo patient once. Never blocks startup."""
    if has_sarvam_key(settings) or settings.nadi_seed_demo.strip() == "0":
        return
    try:
        conn = connect(settings.db_path)
        try:
            seed_demo(conn, app.state.clock.now())
        finally:
            conn.close()
    except Exception:
        log.exception("demo seed failed")


def sweep_photos(app: FastAPI, settings: Settings) -> None:
    """Delete the photo copies of stale or finished prescriptions and any orphan file. Never raises."""
    try:
        conn = connect(settings.db_path)
        try:
            rx_store.sweep(conn, settings, app.state.clock.now())
        finally:
            conn.close()
    except Exception:
        log.exception("photo sweep failed")


async def maybe_sweep(app: FastAPI, settings: Settings) -> bool:
    """Run the photo sweep when `SWEEP_EVERY` of app time has passed since the last one. True if it ran.

    Called from the 5 s heartbeat, so a prescription whose tab was closed loses its photo within about 15 minutes
    (30 for a failed reading, 24 hours for an untouched confirmation) instead of at the next restart (RX-05).
    """
    now = app.state.clock.now()
    last = getattr(app.state, "rx_swept_at", None)
    if last is not None and timedelta(0) <= now - last < SWEEP_EVERY:
        return False
    app.state.rx_swept_at = now
    await asyncio.to_thread(sweep_photos, app, settings)
    return True


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=settings.log_level.upper())
        logging.getLogger().setLevel(settings.log_level.upper())
        settings.nadi_runtime_dir.mkdir(parents=True, exist_ok=True)
        init_db(settings.db_path)
        app.state.settings = settings
        app.state.ref = get_reference_data(settings.nadi_data_dir)  # fails fast on bad data
        app.state.clock = Clock(db_path=settings.db_path)  # offset survives a restart
        run_janitor(app, settings)  # after init_db: failed reads, stale confirmations, orphan photo copies
        run_demo_seed(app, settings)  # demo mode only; after init_db so the tables exist
        app.state.rx_swept_at = app.state.clock.now()  # the startup janitor was the first sweep
        app.state.bus = EventBus()
        app.state.providers = build_providers(settings, app.state.bus)  # the only live-vs-demo switch
        log_providers(settings, app.state.providers)
        app.state.scheduler = None
        if settings.nadi_scheduler_enabled:
            scheduler = build_scheduler(app, settings)
            scheduler.start()
            app.state.scheduler = scheduler
            log.info("scheduler started pid=%s", os.getpid())
        try:
            yield
        finally:
            if app.state.scheduler is not None:
                app.state.scheduler.shutdown(wait=False)

    app = FastAPI(title="Nadi", lifespan=lifespan)
    # Also set eagerly so routes work even when lifespan is not run.
    app.state.settings = settings
    app.state.clock = Clock()
    app.state.bus = EventBus()
    app.state.providers = build_providers(settings, app.state.bus)
    app.state.scheduler = None
    include_api_routers(app)
    app.add_middleware(debug_trace.TraceMiddleware)  # dev trace: a pass-through unless NADI_DEBUG_TRACE=1
    app.add_middleware(HostOriginGuard, allowed_hosts=settings.allowed_hosts)
    app.mount("/static", RevalidatingStaticFiles(directory=_WEB), name="static")
    return app


app = create_app()
