"""FastAPI application factory.

Run (from the project root):
    uvicorn app.main:app --app-dir backend --reload
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api.chat_routes import router as chat_router
from .api.routes import router
from .config import PROJECT_ROOT, Settings, get_settings
from .container import Container, build_container
from .errors import AppError, ErrorCode
from .logging_setup import configure_logging

log = logging.getLogger(__name__)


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
        log.info("Digital Twin API %s started (YouTube API key: %s)", __version__,
                 "set" if container.ingestion.data_api.available else "not set")
        yield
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

    app.include_router(router)
    app.include_router(chat_router)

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
