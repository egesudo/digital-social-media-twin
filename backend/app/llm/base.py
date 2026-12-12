"""Provider-independent LLM interface.

The RAG engine only knows `LLMClient.complete_json`: give it a system prompt, messages
and a JSON schema, get back parsed JSON plus usage numbers. Swapping Claude for another
provider (or a fake in tests) means writing one class with this method.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class LLMResult:
    data: dict
    model: str                 # the model that actually served the request
    usage: LLMUsage = field(default_factory=LLMUsage)
    latency_ms: int = 0
    cost_usd: float | None = None
    provider: str = ""


@dataclass(frozen=True)
class LLMRequest:
    purpose: str               # "answer" | "rewrite" — for logging/cost reports
    model: str
    system: str
    messages: list[dict]       # [{"role": "user"|"assistant", "content": str}]
    schema: dict               # JSON schema of the expected output
    max_tokens: int = 16000
    effort: str | None = None
    cache_system: bool = True  # system prompt is stable per persona → prompt caching
    allow_fallback: bool = False


class LLMClient(Protocol):
    provider: str

    @property
    def configured(self) -> bool: ...

    def complete_json(self, req: LLMRequest) -> LLMResult:
        """Raise AppError(LLM_*) on failure; never return unparsed text."""
        ...


# USD per 1M tokens (Anthropic first-party list prices, from the claude-api skill,
# cached 2026-11-03). Cache writes are 1.25x input (5-minute TTL).
# Verify against https://platform.claude.com pricing before relying on totals.
PRICES: dict[str, dict[str, float]] = {
    "claude-opus-5-5": {"in": 4.00, "out": 20.00, "cache_read": 0.20},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10},
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01},
    "claude-opus-5": {"in": 5.00, "out": 25.00, "cache_read": 0.50},
    "claude-opus-4-8": {"in": 5.00, "out": 25.00, "cache_read": 0.50},
    "claude-sonnet-5": {"in": 2.00, "out": 10.00, "cache_read": 0.20},
}


def estimate_cost(model: str, usage: LLMUsage) -> float | None:
    p = PRICES.get(model)
    if p is None:
        return None
    return round((usage.input_tokens * p["in"] + usage.output_tokens * p["out"]
                  + usage.cache_read_tokens * p["cache_read"]
                  + usage.cache_write_tokens * p["in"] * 1.25) / 1_000_000, 6)
