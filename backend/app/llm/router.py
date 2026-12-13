"""The app's single LLM handle. Which engine answers is a setting, switchable at runtime.

    none    free, no model at all: answers are verbatim transcript excerpts (rag/extractive.py),
            topic labels are keywords (rag/keywords.py). The default.
    ollama  free, a local model on this computer (llm/ollama.py).
    claude  paid: Claude API (llm/claude.py). Used only when chosen explicitly, so a key
            left in .env never spends money by itself.

Requests carry Claude model names from the settings (answer/fast/classify). When Ollama is
active they are served by the one local model the user picked.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

from ..errors import AppError, ErrorCode
from .base import LLMRequest, LLMResult
from .claude import ClaudeClient
from .ollama import OllamaClient

Provider = Literal["none", "ollama", "claude"]
PROVIDERS: tuple[str, ...] = ("none", "ollama", "claude")


class LLMRouter:
    def __init__(self, provider: str, claude: ClaudeClient, ollama: OllamaClient):
        self.claude = claude
        self.ollama = ollama
        self.select(provider)

    def select(self, provider: str) -> None:
        if provider not in PROVIDERS:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"Unknown answer engine '{provider}'",
                           http_status=422, details={"allowed": list(PROVIDERS)})
        self.active: str = provider

    @property
    def _engine(self):
        return {"claude": self.claude, "ollama": self.ollama}.get(self.active)

    @property
    def provider(self) -> str:
        return {"claude": "anthropic", "ollama": "ollama"}.get(self.active, "none")

    @property
    def configured(self) -> bool:
        engine = self._engine
        return engine is not None and engine.configured

    @property
    def free(self) -> bool:
        return self.active != "claude"

    def complete_json(self, req: LLMRequest) -> LLMResult:
        engine = self._engine
        if engine is None:
            raise AppError(ErrorCode.LLM_NOT_CONFIGURED, "No language model is enabled "
                           "(free excerpt mode)", http_status=503)
        if engine is self.ollama:
            req = replace(req, model=self.ollama.model)
        return engine.complete_json(req)

    # Claude credentials stay manageable while another engine is active.
    def set_api_key(self, api_key: str | None) -> None:
        self.claude.set_api_key(api_key)

    @property
    def credential_source(self) -> str | None:
        return self.claude.credential_source
