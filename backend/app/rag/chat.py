"""Persona chat: one question in, one validated, cited answer out.

    question
     → (follow-up?) rewrite into a standalone search query   [model, or a free heuristic]
     → retrieval + reranking within this persona only        [local, free]
     → evidence gate: best reranker score too low → abstain without any model call
     → answer:  excerpt mode (no model, free)  → verbatim passages (extractive.py)
                local model / Claude           → structured output → validation.py
     → persist message, citations, LLM usage/cost, retrieval debug

Everything is stored so the evidence inspector (and Phase 5 evaluation) can show exactly
what the model saw and why each citation exists.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import Citation, Conversation, LLMCall, Message, Persona, utcnow
from ..errors import AppError, ErrorCode
from ..ingestion.language import TR_STOPWORDS
from ..llm.base import LLMClient, LLMRequest, LLMResult
from ..llm.recording import record_call
from .extractive import extractive_answer, followup_query, gate_closed, recheck_followup
from .prompts import (
    ANSWER_SCHEMA,
    REWRITE_SCHEMA,
    REWRITE_SYSTEM,
    build_rewrite_messages,
    build_system_prompt,
    build_turn_message,
)
from .retrieval import RetrievalResult, Retriever
from .text import fold, words
from .validation import ValidatedAnswer, validate_answer
from .vector_index import SearchFilters

log = logging.getLogger(__name__)
_TR_LETTERS = set("çğıöşüÇĞİÖŞÜ")
_TR_STOP_FOLDED = {fold(w) for w in TR_STOPWORDS}


def guess_language(text: str, default: str = "en") -> str:
    """For short questions (our TR/EN detector needs ~20 words)."""
    if any(c in _TR_LETTERS for c in text):
        return "tr"
    toks = words(text)
    tr_hits = sum(t in _TR_STOP_FOLDED for t in toks)
    if tr_hits >= 1 and tr_hits >= len(toks) / 6:
        return "tr"
    if toks and any(t in {"the", "what", "how", "why", "do", "is", "are", "you"} for t in toks):
        return "en"
    return default


@dataclass
class ChatTurn:
    user_message: Message
    assistant_message: Message
    answer: ValidatedAnswer
    retrieval: RetrievalResult


def _local_answer_failed(exc: AppError) -> bool:
    """A local model's own failure on this answer (too slow, cut off, malformed output), as
    opposed to a setup problem (Ollama not running, model not pulled) the user must fix."""
    return exc.code in (ErrorCode.LLM_TRUNCATED, ErrorCode.LLM_BAD_OUTPUT, ErrorCode.LLM_ERROR) \
        or (exc.code == ErrorCode.LLM_UNAVAILABLE and exc.http_status == 504)


def _excerpt_fallback(retrieval, settings, language: str, reason: str) -> ValidatedAnswer:
    """Small local models often fail where Claude does not (measured with qwen2.5:1.5b: 6/10
    set abstain=true while citing sources, 4/10 timed out or were cut off). Showing the
    verbatim passages instead keeps the local engine never worse than the free excerpt mode."""
    answer = extractive_answer(retrieval, settings, language)
    answer.flags["model_fallback"] = 1
    log.info("local model answer failed (%s); showing excerpts instead", reason)
    return answer


class ChatService:
    def __init__(self, settings: Settings, retriever: Retriever, llm: LLMClient):
        self.settings = settings
        self.retriever = retriever
        self.llm = llm

    # ---- helpers -----------------------------------------------------------------
    def _history(self, conversation: Conversation) -> list[tuple[str, str]]:
        msgs = [(m.role, m.content) for m in conversation.messages]
        return msgs[-2 * self.settings.history_turns:]

    def _record_call(self, db: Session, persona_id: str, purpose: str, result: LLMResult | None,
                     model: str, status: str = "ok") -> LLMCall:
        return record_call(db, self.llm, persona_id, purpose, result, model, status)

    def _rewrite(self, db: Session, persona: Persona, history: list[tuple[str, str]],
                 question: str, calls: list[LLMCall]) -> str:
        """Follow-ups like 'and for juniors?' retrieve nothing on their own. A failed
        rewrite is not fatal: we fall back to the raw question."""
        if not history:
            return question
        model = self.settings.llm_fast_model
        try:
            res = self.llm.complete_json(LLMRequest(
                purpose="rewrite", model=model, system=REWRITE_SYSTEM,
                messages=build_rewrite_messages(history, question), schema=REWRITE_SCHEMA,
                max_tokens=2000, effort="low", cache_system=False))
        except AppError as exc:
            log.warning("query rewrite failed (%s); using raw question", exc.code)
            calls.append(self._record_call(db, persona.id, "rewrite", None, model, exc.code.value))
            return question
        calls.append(self._record_call(db, persona.id, "rewrite", res, model))
        query = str(res.data.get("query", "")).strip()
        return query or question

    # ---- main entry ----------------------------------------------------------------
    def ask(self, db: Session, conversation: Conversation, question: str,
            filters: SearchFilters | None = None) -> ChatTurn:
        t0 = time.perf_counter()
        question = question.strip()
        if not question:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Question is empty", http_status=422)
        persona = db.get(Persona, conversation.persona_id)
        use_model = self.llm.configured  # False → free excerpt mode

        history = self._history(conversation)
        default_lang = guess_language(question, persona.language_list[0]
                                      if persona.language_list else "en")
        calls: list[LLMCall] = []
        if use_model:
            search_query = self._rewrite(db, persona, history, question, calls)
            retrieval = self.retriever.retrieve(db, persona.id, search_query, filters)
        else:
            search_query = followup_query(history, question)
            retrieval = self.retriever.retrieve(db, persona.id, search_query, filters,
                                                top_k=self.settings.extractive_max_passages)
            if search_query != question:
                recheck_followup(self.retriever.reranker, question, retrieval, self.settings,
                                 default_lang)
        if retrieval.indexed_chunks == 0:
            raise AppError(ErrorCode.NOT_INDEXED,
                           "This persona has no indexed videos yet; add and ingest videos first",
                           http_status=409)

        weak_dense = retrieval.best_dense < self.settings.min_dense_similarity
        no_keyword_hit = not any(c.keyword_rank for c in retrieval.candidates)
        closed = gate_closed(retrieval, self.settings, default_lang) or (weak_dense and no_keyword_hit)
        if not use_model:
            answer = extractive_answer(retrieval, self.settings, default_lang)
            if closed and not answer.abstained:
                answer.abstained, answer.claims = True, []
                answer.flags["evidence_gate"] = 1
        elif closed:
            answer = ValidatedAnswer(language=default_lang, abstained=True, claims=[],
                                     followups=[], flags={"evidence_gate": 1})
        else:
            messages = [{"role": r, "content": t} for r, t in history]
            messages.append({"role": "user",
                             "content": build_turn_message(question, retrieval.evidence)})
            model = self.settings.llm_answer_model
            local = getattr(self.llm, "active", None) == "ollama"
            try:
                res = self.llm.complete_json(LLMRequest(
                    purpose="answer", model=model, system=build_system_prompt(persona),
                    messages=messages, schema=ANSWER_SCHEMA, max_tokens=16000,
                    effort=self.settings.llm_answer_effort, allow_fallback=True))
            except AppError as exc:
                if not (local and _local_answer_failed(exc)):
                    db.rollback()
                    raise
                calls.append(self._record_call(db, persona.id, "answer", None, model, "error"))
                answer = _excerpt_fallback(retrieval, self.settings, default_lang, exc.code.value)
            else:
                calls.append(self._record_call(db, persona.id, "answer", res, model))
                answer = validate_answer(res.data, retrieval.evidence,
                                         allow_general=persona.allow_general_knowledge,
                                         default_language=default_lang)
                if local and answer.flags.get("sourced_claim_while_abstaining"):
                    answer = _excerpt_fallback(retrieval, self.settings, default_lang,
                                               "inconsistent")

        user_msg = Message(conversation_id=conversation.id, role="user", content=question)
        db.add(user_msg)
        db.flush()
        assistant = Message(
            conversation_id=conversation.id, role="assistant", content=answer.text,
            answer_json=json.dumps(answer.to_dict(), ensure_ascii=False),
            abstained=answer.abstained, language=answer.language, search_query=search_query,
            retrieval_debug=json.dumps({**retrieval.debug(),
                                        "evidence_blocks": [e.to_dict() for e in retrieval.evidence]},
                                       ensure_ascii=False, default=str),
            latency_ms=int((time.perf_counter() - t0) * 1000),
            created_at=utcnow(),
        )
        db.add(assistant)
        db.flush()
        by_sid = {e.sid: e for e in retrieval.evidence}
        for idx, claim in enumerate(answer.claims):
            for sid in claim.source_ids:
                ev = by_sid[sid]
                assistant.citations.append(Citation(
                    claim_index=idx, source_id=sid, chunk_id=ev.chunk_ids[0],
                    video_id=ev.video_id, label=claim.type, excerpt=claim.quote,
                    excerpt_verified=claim.quote_verified, start_s=ev.start, end_s=ev.end))
        for call in calls:
            call.message_id = assistant.id
        if not conversation.title:
            conversation.title = question[:80]
        conversation.updated_at = utcnow()
        persona.last_used_at = utcnow()
        db.commit()
        log.info("answer persona=%s abstained=%s claims=%d flags=%s %dms", persona.id,
                 answer.abstained, len(answer.claims), answer.flags, assistant.latency_ms)
        return ChatTurn(user_msg, assistant, answer, retrieval)
