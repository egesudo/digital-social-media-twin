"""FastAPI application factory.

Run (from the project root):
    uvicorn app.main:app --app-dir backend --reload
"""

from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api.chat_routes import router as chat_router
from .api.routes import router
from .api.setup_routes import router as setup_router
from .config import PROJECT_ROOT, Settings, get_settings
from .container import Container, build_container
from .errors import AppError, ErrorCode
from .logging_setup import configure_logging

log = logging.getLogger(__name__)

# Windows takes MIME types from the registry, where .js is sometimes "text/plain";
# browsers refuse to run ES modules served like that. Pin the types the UI needs.
for _type, _ext in (("text/javascript", ".js"), ("text/javascript", ".mjs"), ("text/css", ".css"),
                    ("application/json", ".json"), ("image/svg+xml", ".svg"), ("font/woff2", ".woff2")):
    mimetypes.add_type(_type, _ext)

# The UI loads nothing from other origins except YouTube thumbnails; transcript text is
# rendered as text, and this CSP is a second line of defence. (Not applied to /docs,
# which loads Swagger UI from a CDN.)
UI_CSP = ("default-src 'self'; img-src 'self' https://i.ytimg.com data:; style-src 'self'; "
          "script-src 'self'; font-src 'self'; connect-src 'self'; object-src 'none'; "
          "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
_API_PREFIXES = ("/api/", "/docs", "/redoc", "/openapi.json")


def _error(status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message,
                                           "details": details or {}}})


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    container = container or build_container(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.start_worker:
            container.worker.start()
            container.scheduler.start()  # channel re-sync + topic labelling
        log.info("Digital Twin API %s started (YouTube API key: %s, auto-sync: %s, "
                 "topic labels: %s)", __version__,
                 "set" if container.ingestion.data_api.available else "not set",
                 f"every {settings.sync_interval_hours:g} h" if settings.sync_enabled else "off",
                 "on" if container.classifier.enabled else "off")
        yield
        container.scheduler.stop()
        container.worker.stop()

    app = FastAPI(title="Digital Social Media Twin API", version=__version__, lifespan=lifespan)
    app.state.container = container

    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError):
        return _error(exc.http_status, exc.code.value, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError):
        return _error(422, ErrorCode.VALIDATION_ERROR.value, "Request validation failed",
                      {"errors": [{"loc": list(e.get("loc", [])), "msg": e.get("msg")}
                                  for e in exc.errors()]})

    @app.exception_handler(Exception)
    async def _unhandled(_req: Request, exc: Exception):  # pragma: no cover - safety net
        log.exception("unhandled error")
        return _error(500, ErrorCode.INTERNAL.value, "Internal server error")

    @app.middleware("http")
    async def _ui_headers(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith(_API_PREFIXES):
            response.headers["Content-Security-Policy"] = UI_CSP
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-cache"  # revalidate (ETag) so updates show up
        return response

    app.include_router(router)
    app.include_router(chat_router)
    app.include_router(setup_router)

    frontend = PROJECT_ROOT / "frontend"
    if (frontend / "index.html").exists():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    else:  # until the Phase 4 UI exists, send visitors to the interactive API docs
        @app.get("/", include_in_schema=False)
        def _root():
            return RedirectResponse("/docs")
    return app


def __getattr__(name: str):
    # `uvicorn app.main:app` imports this lazily, so importing the module (e.g. in tests)
    # doesn't create a database or start a worker as a side effect.
    if name == "app":
        return create_app()
    raise AttributeError(name)
