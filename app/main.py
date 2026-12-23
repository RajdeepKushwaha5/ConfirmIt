"""App factory: routers, static pages, health checks, and the background job worker."""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import dashboard, intake, kipps_callbacks
from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_session_factory
from app.integrations.kipps import HttpKipps, KippsPort, RecordingKipps
from app.worker import run_due_jobs

log = logging.getLogger("confirmit")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
PAGES = {"/": "store.html", "/courier": "courier.html", "/dashboard": "dashboard.html", "/call": "call.html"}


def make_kipps(settings: Settings) -> KippsPort:
    if settings.kipps_live:
        return HttpKipps(settings.kipps_api_key, settings.kipps_base_url, settings.kipps_agent_uuid,
                         whatsapp_number=settings.kipps_whatsapp_number)
    log.warning("KIPPS_API_KEY not set: demo mode, Kipps calls are recorded and shown on the dashboard")
    return RecordingKipps()


def _worker_loop(app: FastAPI, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            run_due_jobs(app.state.session_factory, app.state.kipps, app.state.settings)
        except Exception:  # the loop must survive anything; each job already records its own failure
            log.exception("worker pass failed")
        stop.wait(app.state.settings.worker_poll_seconds)


def create_app(settings: Settings | None = None, kipps: KippsPort | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or get_settings()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    engine = make_engine(settings.database_url)
    init_db(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = threading.Event()
        thread = threading.Thread(target=_worker_loop, args=(app, stop), daemon=True, name="confirmit-worker")
        if start_worker:
            thread.start()
        yield
        stop.set()
        if start_worker:
            thread.join(timeout=5)
        engine.dispose()

    app = FastAPI(title="ConfirmIt", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = make_session_factory(engine)
    app.state.kipps = kipps or make_kipps(settings)
    app.include_router(intake.router)
    app.include_router(kipps_callbacks.router)
    app.include_router(dashboard.router)

    @app.exception_handler(RequestValidationError)
    async def log_rejected_kipps_calls(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Log which fields a rejected Kipps call carried (names only, never values) to debug node setups."""
        if request.url.path.startswith("/kipps/"):
            body = exc.body if isinstance(exc.body, dict) else {}
            log.warning("rejected Kipps call to %s: sent fields %s; errors %s", request.url.path.rsplit("/", 1)[-1],
                        sorted(body), [".".join(map(str, e["loc"])) for e in exc.errors()])
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, str]:
        with app.state.session_factory() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ready", "kipps": "live" if settings.kipps_live else "demo"}

    for path, page in PAGES.items():
        app.add_api_route(path, _page(page), methods=["GET"], include_in_schema=False)
    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=WEB_DIR / "static", check_dir=False), name="static")
    return app


def _page(name: str):  # type: ignore[no-untyped-def]
    def serve() -> FileResponse:
        return FileResponse(WEB_DIR / name)

    return serve
