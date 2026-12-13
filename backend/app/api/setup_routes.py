"""Setup screen endpoints (Phase 6): key status, saving keys to the local .env, connection
tests and model download.

These endpoints write secrets to disk, so they answer only requests that are provably from
this computer:
  * the TCP peer is a loopback address (a LAN visitor is refused even if the server was
    started with --host 0.0.0.0);
  * the Host header names localhost / 127.0.0.1 / ::1, which defeats DNS rebinding
    (a hostile page that re-points its own domain at 127.0.0.1 still sends its own Host);
  * an Origin header, when present, must be the same origin, so another site open in the
    browser cannot post to them (CSRF);
  * requests that change something must be JSON, which a cross-site form cannot send
    without a CORS preflight that this app never approves.
"""

from __future__ import annotations

import ipaddress
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..container import Container
from ..errors import AppError, ErrorCode
from ..setup_service import SetupService
from .deps import get_container

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _forbidden(reason: str) -> AppError:
    return AppError(ErrorCode.FORBIDDEN, "Setup is only available on this computer "
                    "(open the app at http://127.0.0.1)", http_status=403,
                    details={"reason": reason})


def local_only(request: Request) -> None:
    if not _is_loopback(request.client.host if request.client else None):
        raise _forbidden("remote_client")
    host_header = request.headers.get("host", "")
    hostname = urlsplit(f"//{host_header}").hostname or ""
    if hostname not in LOCAL_HOSTNAMES:
        raise _forbidden("host")
    origin = request.headers.get("origin")
    if origin is not None:
        o = urlsplit(origin)
        if o.hostname not in LOCAL_HOSTNAMES or o.netloc != host_header:
            raise _forbidden("origin")
    if request.method not in ("GET", "HEAD"):
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise _forbidden("content_type")


router = APIRouter(prefix="/api/v1/setup", dependencies=[Depends(local_only)], tags=["setup"])


def get_setup(request: Request) -> SetupService:
    c: Container = get_container(request)
    svc = getattr(request.app.state, "setup", None)
    if svc is None or svc.c is not c:
        svc = request.app.state.setup = SetupService(c)
    return svc


S = Annotated[SetupService, Depends(get_setup)]


class KeysIn(BaseModel):
    anthropic_api_key: str | None = Field(default=None, max_length=400)
    youtube_api_key: str | None = Field(default=None, max_length=400)
    clear: list[str] = Field(default_factory=list, description='"anthropic" and/or "youtube"')


class EngineIn(BaseModel):
    provider: str = Field(description='"none" (free excerpts), "ollama" (free, local) or "claude"')
    ollama_model: str | None = Field(default=None, max_length=120)


class UrlIn(BaseModel):
    url: str | None = Field(default=None, max_length=500)


@router.get("/status")
def setup_status(svc: S) -> dict:
    return svc.status()


@router.post("/keys")
def save_keys(body: KeysIn, svc: S) -> dict:
    bad = [k for k in body.clear if k not in ("anthropic", "youtube")]
    if bad:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown key name", http_status=422,
                       details={"clear": bad})
    return svc.save_keys(body.anthropic_api_key, body.youtube_api_key, body.clear)


@router.post("/engine")
def save_engine(body: EngineIn, svc: S) -> dict:
    return svc.save_engine(body.provider, body.ollama_model)


@router.post("/test/ollama")
def test_ollama(body: EngineIn, svc: S) -> dict:
    return svc.test_ollama(body.ollama_model)


@router.post("/test/claude")
def test_claude(svc: S) -> dict:
    return svc.test_claude()


@router.post("/test/youtube")
def test_youtube(body: UrlIn, svc: S) -> dict:
    return svc.test_youtube(body.url or None)


@router.post("/test/transcript")
def test_transcript(body: UrlIn, svc: S) -> dict:
    if not body.url:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Give a video or channel link",
                       http_status=422, details={"field": "url"})
    return svc.test_transcript(body.url)


@router.post("/models/prepare")
def prepare_models(svc: S) -> dict:
    return svc.prepare_models()
