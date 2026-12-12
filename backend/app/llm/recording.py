"""One `LLMCall` row per model request (answer, rewrite, classify): the raw material
for the usage/cost numbers."""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..db.models import LLMCall
from .base import LLMClient, LLMResult


def record_call(db: Session, llm: LLMClient, persona_id: str | None, purpose: str,
                result: LLMResult | None, model: str, status: str = "ok") -> LLMCall:
    call = LLMCall(persona_id=persona_id, purpose=purpose,
                   provider=getattr(llm, "provider", "unknown"),
                   model=result.model if result else model, status=status)
    if result:
        u = result.usage
        call.input_tokens, call.output_tokens = u.input_tokens, u.output_tokens
        call.cache_read_tokens, call.cache_write_tokens = u.cache_read_tokens, u.cache_write_tokens
        call.latency_ms, call.cost_usd = result.latency_ms, result.cost_usd
    db.add(call)
    return call
