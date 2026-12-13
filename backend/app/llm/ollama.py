"""Free, local LLM through Ollama (https://ollama.com), implementing LLMClient.

Ollama runs open-weight models on the user's own computer: no account, no key, no cost.
We use its documented chat endpoint with structured outputs:

    POST {base}/api/chat  {"model", "messages", "format": <JSON schema>, "stream": false,
                           "options": {"temperature", "num_ctx", "num_predict"}}
    → {"message": {"content": "<JSON text>"}, "prompt_eval_count", "eval_count", …}

Two things matter for correctness:
* `num_ctx`: Ollama's default context window is small and it silently drops the start of
  a longer prompt (our system prompt with the rules), so we always send a larger one.
* small models do not always follow the rules; every answer still goes through the same
  deterministic validation as Claude's (`rag/validation.py`), so an invented quote is
  downgraded or removed, never shown as the creator's words.
"""

from __future__ import annotations

import json
import logging
import time

import httpx

from ..errors import AppError, ErrorCode
from .base import LLMRequest, LLMResult, LLMUsage

log = logging.getLogger(__name__)
DEFAULT_URL = "http://127.0.0.1:11434"


class OllamaClient:
    provider = "ollama"

    def __init__(self, base_url: str = DEFAULT_URL, model: str = "", *, timeout: float = 300.0,
                 num_ctx: int = 8192, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.num_ctx = num_ctx
        # no proxy: the server is on this computer (a corporate proxy would swallow the call)
        self._http = client or httpx.Client(timeout=timeout, trust_env=False)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)

    def set_model(self, model: str) -> None:
        self.model = model.strip()

    # ---- status (setup screen) --------------------------------------------------------------
    def installed_models(self) -> list[str]:
        """Names of the models pulled into this Ollama; raises LLM_UNAVAILABLE if not running."""
        try:
            r = self._http.get(f"{self.base_url}/api/tags", timeout=3.0)
            r.raise_for_status()
            return sorted(m.get("name", "") for m in r.json().get("models", []) if m.get("name"))
        except (httpx.HTTPError, ValueError) as exc:
            raise AppError(ErrorCode.LLM_UNAVAILABLE,
                           f"Ollama is not running at {self.base_url}", http_status=503,
                           details={"provider": "ollama"}) from exc

    # ---- LLMClient --------------------------------------------------------------------------
    def complete_json(self, req: LLMRequest) -> LLMResult:
        if not self.configured:
            raise AppError(ErrorCode.LLM_NOT_CONFIGURED, "No Ollama model selected", http_status=503)
        messages = [{"role": "system", "content": req.system}, *req.messages]
        body = {"model": self.model, "messages": messages, "format": req.schema, "stream": False,
                "options": {"temperature": 0, "num_ctx": self.num_ctx,
                            "num_predict": min(req.max_tokens, 4096)}}
        t0 = time.perf_counter()
        try:
            r = self._http.post(f"{self.base_url}/api/chat", json=body)
        except httpx.TimeoutException as exc:
            raise AppError(ErrorCode.LLM_UNAVAILABLE, "The local model took too long to answer",
                           http_status=504, details={"provider": "ollama"}) from exc
        except httpx.HTTPError as exc:
            raise AppError(ErrorCode.LLM_UNAVAILABLE, f"Ollama is not running at {self.base_url}",
                           http_status=503, details={"provider": "ollama"}) from exc
        latency = int((time.perf_counter() - t0) * 1000)
        if r.status_code == 404:
            raise AppError(ErrorCode.LLM_NOT_CONFIGURED,
                           f"Model '{self.model}' is not installed: run `ollama pull {self.model}`",
                           http_status=503, details={"provider": "ollama", "model": self.model})
        if r.status_code >= 400:
            raise AppError(ErrorCode.LLM_ERROR, f"Ollama error {r.status_code}: {r.text[:300]}",
                           http_status=502, details={"provider": "ollama"})
        try:
            payload = r.json()
        except ValueError as exc:
            raise AppError(ErrorCode.LLM_BAD_OUTPUT, "Ollama sent an unreadable response",
                           http_status=502, details={"provider": "ollama"}) from exc
        if isinstance(payload, dict) and payload.get("done_reason") == "length":
            raise AppError(ErrorCode.LLM_TRUNCATED, "The local model's answer was cut off",
                           http_status=502, details={"provider": "ollama"})
        try:
            data = json.loads(payload["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise AppError(ErrorCode.LLM_BAD_OUTPUT, "The local model did not return valid JSON",
                           http_status=502, details={"provider": "ollama"}) from exc
        if not isinstance(data, dict):
            raise AppError(ErrorCode.LLM_BAD_OUTPUT, "The local model did not return a JSON object",
                           http_status=502, details={"provider": "ollama"})
        usage = LLMUsage(input_tokens=int(payload.get("prompt_eval_count") or 0),
                         output_tokens=int(payload.get("eval_count") or 0))
        log.info("ollama %s purpose=%s in=%d out=%d %dms", self.model, req.purpose,
                 usage.input_tokens, usage.output_tokens, latency)
        return LLMResult(data=data, model=f"ollama:{self.model}", usage=usage, latency_ms=latency,
                         cost_usd=0.0, provider="ollama")
