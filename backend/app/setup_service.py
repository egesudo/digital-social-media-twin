"""First-run setup: API key status, storing keys locally, connection tests, model download.

Keys entered on the setup screen are written to the .env file on this machine and applied to
the running clients at once. They are never returned to the browser: status only says where
a key comes from and shows its last four characters.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field

from pydantic import SecretStr

from .container import Container
from .env_file import update_env_file
from .errors import AppError, ErrorCode
from .ingestion.pipeline import process
from .ingestion.urls import parse_youtube_url
from .llm.base import LLMRequest
from .llm.ollama import OllamaClient
from .llm.recording import record_call
from .llm.router import PROVIDERS

log = logging.getLogger(__name__)

KEY_SETTINGS = {"anthropic": "ANTHROPIC_API_KEY", "youtube": "YOUTUBE_API_KEY"}
_KEY_RE = re.compile(r"[\x21-\x7e]{20,300}")  # printable ASCII, no spaces or quotes issues
_KEY_PREFIX = {"anthropic": "sk-ant-", "youtube": "AIza"}
# A public channel used only to check that a YouTube key works (1 quota unit).
PROBE_CHANNEL_ID = "UC_x5XG1OV2P6uZZ5FSM9Ttw"
PING_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
               "additionalProperties": False}


def key_hint(value: str | None) -> str | None:
    return f"…{value[-4:]}" if value and len(value) >= 8 else None


def validate_key(kind: str, value: str) -> str:
    value = value.strip()
    if not _KEY_RE.fullmatch(value) or '"' in value or "'" in value:
        raise AppError(ErrorCode.VALIDATION_ERROR, "That does not look like an API key",
                       http_status=422, details={"field": kind})
    if not value.startswith(_KEY_PREFIX[kind]):
        raise AppError(ErrorCode.VALIDATION_ERROR,
                       f"A {kind} key starts with {_KEY_PREFIX[kind]}",
                       http_status=422, details={"field": kind, "prefix": _KEY_PREFIX[kind]})
    return value


def _in_os_environment(name: str) -> bool:
    return any(k.upper() == name for k in os.environ)


@dataclass
class ModelPrep:
    state: str = "idle"  # idle | running | done | error
    error: str | None = None
    seconds: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class SetupService:
    def __init__(self, c: Container):
        self.c = c
        self.prep = ModelPrep()

    @property
    def _claude(self):
        """The Claude client, whichever engine is active (tests may pass a bare fake)."""
        return getattr(self.c.llm, "claude", self.c.llm)

    def engine_status(self) -> dict:
        llm = self.c.llm
        active = getattr(llm, "active", "claude")
        ollama = getattr(llm, "ollama", None)
        out = {"provider": active, "free": active != "claude",
               "ready": active == "none" or llm.configured, "ollama": None}
        if ollama is not None:
            try:
                models, running = ollama.installed_models(), True
            except AppError:
                models, running = [], False
            out["ollama"] = {"url": ollama.base_url, "model": ollama.model, "running": running,
                             "models": models}
        return out

    # ---- status ----------------------------------------------------------------------
    def _key_status(self, kind: str) -> dict:
        s = self.c.settings
        secret = s.anthropic_api_key if kind == "anthropic" else s.youtube_api_key
        value = secret.get_secret_value() if secret else None
        env_name = KEY_SETTINGS[kind]
        source = None
        if value:
            source = "environment" if _in_os_environment(env_name) else "env_file"
        elif kind == "anthropic" and self._claude.configured:
            source = getattr(self._claude, "credential_source", None) or "sdk_profile"
        return {"configured": bool(value) or (kind == "anthropic" and self._claude.configured),
                "source": source, "hint": key_hint(value),
                # an OS environment variable wins over .env at the next start
                "environment_override": _in_os_environment(env_name)}

    def status(self) -> dict:
        from . import __version__
        s = self.c.settings
        reranker = self.c.retriever.reranker
        try:
            free_gb = round(shutil.disk_usage(s.data_dir).free / 1e9, 1)
        except OSError:
            free_gb = None
        return {
            "version": __version__,
            "env_file_exists": s.env_path.exists(),
            "claude": {**self._key_status("anthropic"), "answer_model": s.llm_answer_model,
                       "fast_model": s.llm_fast_model},
            "youtube": self._key_status("youtube"),
            "models": {
                "embedding": {"name": self.c.embedder.name,
                              "loaded": bool(getattr(self.c.embedder, "loaded", True))},
                "reranker": ({"name": reranker.name,
                              "loaded": bool(getattr(reranker, "loaded", True))}
                             if reranker else None),
                "prepare": {"state": self.prep.state, "error": self.prep.error,
                            "seconds": self.prep.seconds},
            },
            "storage": {"data_dir": str(s.data_dir), "free_gb": free_gb},
            "engine": self.engine_status(),
            "worker_alive": self.c.worker.alive, "scheduler_alive": self.c.scheduler.alive,
            "transcript_languages": s.language_list,
        }

    # ---- keys --------------------------------------------------------------------------
    def save_keys(self, anthropic: str | None, youtube: str | None,
                  clear: list[str] | None = None) -> dict:
        """None = leave unchanged; listed in `clear` = remove from .env and the app."""
        clear = clear or []
        updates: dict[str, str | None] = {}
        values = {"anthropic": anthropic, "youtube": youtube}
        for kind, raw in values.items():
            if kind in clear:
                updates[KEY_SETTINGS[kind]] = None
            elif raw is not None and raw.strip():
                updates[KEY_SETTINGS[kind]] = validate_key(kind, raw)
        if not updates:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Nothing to save", http_status=422)
        try:
            update_env_file(self.c.settings.env_path, updates)
        except OSError as exc:
            raise AppError(ErrorCode.INTERNAL, f"Could not write {self.c.settings.env_path}: "
                           f"{exc.strerror or type(exc).__name__}", http_status=500) from exc

        s = self.c.settings
        if "ANTHROPIC_API_KEY" in updates:
            key = updates["ANTHROPIC_API_KEY"]
            s.anthropic_api_key = SecretStr(key) if key else None
            if hasattr(self._claude, "set_api_key"):
                self._claude.set_api_key(key)
        if "YOUTUBE_API_KEY" in updates:
            key = updates["YOUTUBE_API_KEY"]
            s.youtube_api_key = SecretStr(key) if key else None
            self.c.ingestion.data_api.set_key(key)
        log.info("setup: stored %s in %s", ", ".join(sorted(updates)), s.env_path.name)
        return self.status()

    # ---- answer engine -------------------------------------------------------------------
    def save_engine(self, provider: str, ollama_model: str | None = None) -> dict:
        """Choose who writes answers: none (free excerpts), ollama (free, local), claude (paid)."""
        llm = self.c.llm
        if not hasattr(llm, "select"):
            raise AppError(ErrorCode.CONFLICT, "This server's model is fixed", http_status=409)
        if provider not in PROVIDERS:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"Unknown answer engine '{provider}'",
                           http_status=422, details={"allowed": list(PROVIDERS)})
        updates: dict[str, str | None] = {"LLM_PROVIDER": provider}
        if provider == "ollama":
            model = (ollama_model or llm.ollama.model or "").strip()
            if not model or not re.fullmatch(r"[\w.:/\-]{1,120}", model):
                raise AppError(ErrorCode.VALIDATION_ERROR, "Choose an Ollama model",
                               http_status=422, details={"field": "ollama_model"})
            updates["OLLAMA_MODEL"] = model
        if provider == "claude" and not llm.claude.configured:
            raise AppError(ErrorCode.LLM_NOT_CONFIGURED, "Enter a Claude API key first",
                           http_status=422, details={"field": "provider"})
        try:
            update_env_file(self.c.settings.env_path, updates)
        except OSError as exc:
            raise AppError(ErrorCode.INTERNAL, f"Could not write {self.c.settings.env_path}: "
                           f"{exc.strerror or type(exc).__name__}", http_status=500) from exc
        llm.select(provider)
        self.c.settings.llm_provider = provider
        if provider == "ollama":
            llm.ollama.set_model(updates["OLLAMA_MODEL"])
            self.c.settings.ollama_model = updates["OLLAMA_MODEL"]
        log.info("setup: answer engine is now %s", provider)
        return self.status()

    # ---- connection tests ----------------------------------------------------------------
    def _ping(self, client, model: str) -> dict:
        req = LLMRequest(purpose="healthcheck", model=model, system="Reply with ok=true.",
                         messages=[{"role": "user", "content": "ping"}], schema=PING_SCHEMA,
                         max_tokens=1000, effort="low", cache_system=False)
        res = client.complete_json(req)
        with self.c.session_factory() as db:
            record_call(db, client, None, "healthcheck", res, model)
            db.commit()
        return {"ok": bool(res.data.get("ok")), "model": res.model,
                "latency_ms": res.latency_ms, "cost_usd": res.cost_usd}

    def test_claude(self) -> dict:
        """Costs a fraction of a cent: only on request, from the setup page."""
        return self._ping(self._claude, self.c.settings.llm_fast_model)

    def test_ollama(self, model: str | None = None) -> dict:
        ollama = getattr(self.c.llm, "ollama", None)
        if ollama is None:
            raise AppError(ErrorCode.CONFLICT, "This server's model is fixed", http_status=409)
        model = (model or ollama.model or "").strip()
        if not model:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Choose an Ollama model", http_status=422,
                           details={"field": "ollama_model"})
        probe = OllamaClient(ollama.base_url, model, num_ctx=2048)
        return self._ping(probe, model)

    def test_youtube(self, url: str | None = None) -> dict:
        api = self.c.ingestion.data_api
        if url:
            ref = parse_youtube_url(url)
            if ref.kind == "video":
                raise AppError(ErrorCode.UNSUPPORTED_URL, "Give a channel link to test the key",
                               http_status=422)
            channel = api.resolve_channel(ref)
        else:
            channel = api.resolve_channel(parse_youtube_url(
                f"https://www.youtube.com/channel/{PROBE_CHANNEL_ID}"))
        return {"ok": True, "channel_title": channel.title, "channel_id": channel.channel_id}

    def test_transcript(self, url: str) -> dict:
        """Can this machine fetch captions? Fetches one video's transcript; nothing is stored."""
        ref = parse_youtube_url(url)
        video_id = ref.video_id
        title = None
        if ref.kind != "video":
            _, videos = self.c.ingestion.data_api.list_channel_videos(ref, 1)
            if not videos:
                raise AppError(ErrorCode.NOT_FOUND, "The channel has no public videos",
                               http_status=404)
            video_id, title = videos[0].video_id, videos[0].title
        languages = self.c.settings.language_list
        t0 = time.perf_counter()
        raw = self.c.ingestion.transcript_provider.fetch(video_id, languages)
        processed = process(raw)
        return {"ok": True, "video_id": video_id, "title": title,
                "language": raw.language_code, "auto_generated": raw.is_generated,
                "segments": len(processed.segments),
                "seconds": round(time.perf_counter() - t0, 1),
                "sample": [{"start": round(seg.start, 1), "text": seg.text}
                           for seg in processed.segments[:3]]}

    # ---- models ------------------------------------------------------------------------------
    def prepare_models(self) -> dict:
        """Load (and on first run download) the embedding model and reranker in a thread."""
        with self.prep.lock:
            if self.prep.state == "running":
                return self.status()
            self.prep.state, self.prep.error, self.prep.seconds = "running", None, None
        threading.Thread(target=self._prepare, name="model-prep", daemon=True).start()
        return self.status()

    def _prepare(self) -> None:
        t0 = time.perf_counter()
        try:
            self.c.embedder.embed_query("hazırlık / warm-up")
            reranker = self.c.retriever.reranker
            if reranker is not None:
                reranker.scores("warm-up", ["warm-up passage", "another passage"])
            self.prep.state = "done"
        except AppError as exc:
            self.prep.state, self.prep.error = "error", exc.message
        except Exception as exc:  # noqa: BLE001 - surface anything to the setup screen
            log.exception("model preparation failed")
            self.prep.state, self.prep.error = "error", f"{type(exc).__name__}: {exc}"[:300]
        self.prep.seconds = round(time.perf_counter() - t0, 1)
