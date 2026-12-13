"""Claude implementation of LLMClient (official `anthropic` Python SDK).

Request shape (per the claude-api skill, Dec 2026):
- Structured outputs: `output_config.format = {"type": "json_schema", "schema": …}` —
  the first text block is then guaranteed to be valid JSON for the schema.
- Claude Opus 5.5: thinking is always on (adaptive); we omit `thinking` and set
  `output_config.effort` explicitly (its default is "medium").
- Server-side refusal fallback (`fallbacks="default"`, beta `server-side-fallback-2026-07-01`)
  for the answer model: if a safety classifier declines, the API re-runs the request on a
  fallback model inside the same call. Not available for Haiku → only enabled when asked.
- Prompt caching: `cache_control` on the system block. The persona system prompt is
  identical across turns, so later turns read it from cache (Opus 5.5: $0.20 vs $4 / MTok).
- The SDK already retries (429/5xx/connection) with backoff; we only set max_retries.
- Credentials: ANTHROPIC_API_KEY from .env if set; otherwise whatever the SDK's own
  credential chain finds (a profile from `ant auth login`, ANTHROPIC_AUTH_TOKEN, …).
"""

from __future__ import annotations

import json
import logging
import time

import anthropic

from ..errors import AppError, ErrorCode
from .base import LLMRequest, LLMResult, LLMUsage, estimate_cost

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept server-side `fallbacks` (per the skill: Fable 5.x, Opus 5/5.5, Sonnet 5.5).
_FALLBACK_MODELS = ("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")


def map_anthropic_error(exc: Exception) -> AppError:
    """Most specific first: subclasses before their parents."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return AppError(ErrorCode.LLM_AUTH, "Claude API key is invalid or lacks permission",
                        http_status=502)
    if isinstance(exc, anthropic.RateLimitError):
        return AppError(ErrorCode.LLM_RATE_LIMITED, "Claude API rate limit reached; try again soon",
                        http_status=429)
    if isinstance(exc, anthropic.NotFoundError):
        return AppError(ErrorCode.LLM_ERROR, f"Model or endpoint not found: {exc.message}",
                        http_status=502)
    if isinstance(exc, anthropic.BadRequestError):
        return AppError(ErrorCode.LLM_ERROR, f"Claude rejected the request: {exc.message}"[:500],
                        http_status=502)
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500:
            return AppError(ErrorCode.LLM_UNAVAILABLE,
                            f"Claude API is temporarily unavailable ({exc.status_code})",
                            http_status=503)
        return AppError(ErrorCode.LLM_ERROR, f"Claude API error {exc.status_code}: {exc.message}"[:500],
                        http_status=502)
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return AppError(ErrorCode.LLM_UNAVAILABLE, f"Could not reach the Claude API ({type(exc).__name__})",
                        http_status=503)
    return AppError(ErrorCode.LLM_ERROR, f"{type(exc).__name__}: {str(exc)[:300]}", http_status=502)


NOT_CONFIGURED_MSG = ("No Claude API credentials: run `ant auth login` or set ANTHROPIC_API_KEY "
                      "in .env, then restart the server")


def sdk_credentials_available() -> bool:
    """True if the SDK can authenticate without an explicit key (e.g. `ant auth login`)."""
    try:
        from anthropic.lib.credentials import default_credentials
        return default_credentials() is not None
    except Exception as exc:  # a broken profile on disk must not stop the app from starting
        log.warning("could not read Claude SDK credentials: %s", exc)
        return False


class ClaudeClient:
    provider = "anthropic"

    def __init__(self, api_key: str | None, *, timeout: float = 90.0, max_retries: int = 2,
                 enable_fallbacks: bool = True, client=None, sdk_credentials: bool | None = None):
        self._api_key = api_key
        # Checked once at startup; None → detect. After `ant auth login`, restart the server.
        self._sdk_credentials = (sdk_credentials if sdk_credentials is not None
                                 else (not api_key and client is None and sdk_credentials_available()))
        self._enable_fallbacks = enable_fallbacks
        self._client = client
        self._timeout = timeout
        self._max_retries = max_retries

    @property
    def configured(self) -> bool:
        return bool(self._api_key) or self._sdk_credentials or self._client is not None

    @property
    def credential_source(self) -> str | None:
        if self._api_key:
            return "api_key"
        if self._sdk_credentials:
            return "sdk_profile"
        return "client" if self._client is not None else None

    def set_api_key(self, api_key: str | None) -> None:
        """Swap the key at runtime (setup screen). The next request builds a new SDK
        client; requests already in flight finish with the old one."""
        self._api_key = api_key or None
        self._client = None
        self._sdk_credentials = not self._api_key and sdk_credentials_available()

    def _sdk(self):
        if self._client is None:
            opts = {"timeout": self._timeout, "max_retries": self._max_retries}
            if self._api_key:
                self._client = anthropic.Anthropic(api_key=self._api_key, **opts)
            elif self._sdk_credentials:
                self._client = anthropic.Anthropic(**opts)  # SDK resolves the profile itself
            else:
                raise AppError(ErrorCode.LLM_NOT_CONFIGURED, NOT_CONFIGURED_MSG, http_status=503)
        return self._client

    def build_params(self, req: LLMRequest) -> dict:
        system_block = {"type": "text", "text": req.system}
        if req.cache_system:
            system_block["cache_control"] = {"type": "ephemeral"}
        output_config: dict = {"format": {"type": "json_schema", "schema": req.schema}}
        if req.effort:
            output_config["effort"] = req.effort
        params = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "system": [system_block],
            "messages": req.messages,
            "output_config": output_config,
        }
        if (req.allow_fallback and self._enable_fallbacks
                and req.model.startswith(_FALLBACK_MODELS)):
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def complete_json(self, req: LLMRequest) -> LLMResult:
        params = self.build_params(req)
        sdk = self._sdk()
        t0 = time.perf_counter()
        try:
            if "betas" in params:
                response = sdk.beta.messages.create(**params)
            else:
                response = sdk.messages.create(**params)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped to our codes
            err = map_anthropic_error(exc)
            log.warning("claude %s call failed: %s (request_id=%s)", req.purpose, err.code,
                        getattr(getattr(exc, "response", None), "headers", {}).get("request-id"))
            raise err from exc
        latency = int((time.perf_counter() - t0) * 1000)

        u = response.usage
        usage = LLMUsage(
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        served_by = getattr(response, "model", req.model) or req.model

        # Always check stop_reason before reading content.
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise AppError(ErrorCode.LLM_REFUSED,
                           f"The model declined to answer (category: {category})",
                           http_status=422, details={"category": category})
        if response.stop_reason == "max_tokens":
            raise AppError(ErrorCode.LLM_TRUNCATED, "Model output hit max_tokens", http_status=502)

        text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), None)
        if text is None:
            raise AppError(ErrorCode.LLM_BAD_OUTPUT, "Response contained no text block",
                           http_status=502)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AppError(ErrorCode.LLM_BAD_OUTPUT, "Response was not valid JSON",
                           http_status=502) from exc

        log.info("claude %s model=%s in=%d out=%d cache_read=%d cache_write=%d %dms",
                 req.purpose, served_by, usage.input_tokens, usage.output_tokens,
                 usage.cache_read_tokens, usage.cache_write_tokens, latency)
        return LLMResult(data=data, model=served_by, usage=usage, latency_ms=latency,
                         cost_usd=estimate_cost(served_by, usage), provider=self.provider)
