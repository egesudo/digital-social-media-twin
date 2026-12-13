"""Phase 3 endpoints: conversations, asking questions, evidence inspection, retrieval
debugging, re-indexing and usage/cost statistics."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..container import Container
from ..db.models import Conversation, LLMCall, Message
from ..errors import NotFoundError
from ..rag.classify import videos_with_topics
from ..rag.vector_index import SearchFilters
from . import schemas as s
from .deps import get_container, get_db

router = APIRouter(prefix="/api/v1")
NO_MATCH = "-"  # a video id that cannot exist
DB = Annotated[Session, Depends(get_db)]
C = Annotated[Container, Depends(get_container)]


# ---- helpers -----------------------------------------------------------------------
def _get_conversation(db: Session, conversation_id: str) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise NotFoundError("Conversation", conversation_id)
    return conv


def _usage(db: Session, message_id: str) -> s.MessageUsage:
    row = db.execute(select(func.count(LLMCall.id), func.sum(LLMCall.input_tokens),
                            func.sum(LLMCall.output_tokens), func.sum(LLMCall.cache_read_tokens),
                            func.sum(LLMCall.cost_usd))
                     .where(LLMCall.message_id == message_id)).one()
    return s.MessageUsage(llm_calls=row[0] or 0, input_tokens=row[1] or 0,
                          output_tokens=row[2] or 0, cache_read_tokens=row[3] or 0,
                          cost_usd=round(row[4], 6) if row[4] is not None else None)


def message_out(db: Session, m: Message) -> s.MessageOut:
    out = s.MessageOut(id=m.id, role=m.role, content=m.content, created_at=m.created_at,
                       language=m.language, abstained=m.abstained, search_query=m.search_query,
                       latency_ms=m.latency_ms)
    if m.role != "assistant" or not m.answer_json:
        return out
    answer = json.loads(m.answer_json)
    debug = json.loads(m.retrieval_debug or "{}")
    blocks = {b["sid"]: b for b in debug.get("evidence_blocks", [])}
    out.claims = [s.ClaimOut(**c) for c in answer.get("claims", [])]
    cited: list[str] = []
    for c in out.claims:
        for sid in c.source_ids:
            if sid not in cited and sid in blocks:
                cited.append(sid)
    out.sources = [s.SourceRef(sid=sid, video_id=blocks[sid]["video_id"],
                               youtube_video_id=blocks[sid]["youtube_video_id"],
                               video_title=blocks[sid]["video_title"], url=blocks[sid]["url"],
                               start=blocks[sid]["start"], end=blocks[sid]["end"],
                               published_at=blocks[sid]["published_at"],
                               excerpt=blocks[sid]["text"][:400],
                               language=blocks[sid].get("language"))
                   for sid in cited]
    out.followups = answer.get("followups", [])
    out.flags = answer.get("flags", {})
    out.usage = _usage(db, m.id)
    return out


def _conv_out(db: Session, conv: Conversation) -> s.ConversationOut:
    count = db.scalar(select(func.count(Message.id)).where(Message.conversation_id == conv.id))
    return s.ConversationOut(id=conv.id, persona_id=conv.persona_id, title=conv.title,
                             created_at=conv.created_at, updated_at=conv.updated_at,
                             message_count=count or 0)


# ---- conversations -------------------------------------------------------------------
@router.post("/personas/{persona_id}/conversations", response_model=s.ConversationOut,
             status_code=201, tags=["chat"])
def create_conversation(persona_id: str, body: s.ConversationCreate, db: DB, c: C):
    c.ingestion.get_persona(db, persona_id)
    conv = Conversation(persona_id=persona_id, title=body.title.strip())
    db.add(conv)
    db.commit()
    return _conv_out(db, conv)


@router.get("/personas/{persona_id}/conversations", response_model=list[s.ConversationOut],
            tags=["chat"])
def list_conversations(persona_id: str, db: DB, c: C):
    c.ingestion.get_persona(db, persona_id)
    convs = db.scalars(select(Conversation).where(Conversation.persona_id == persona_id)
                       .order_by(Conversation.updated_at.desc())).all()
    return [_conv_out(db, cv) for cv in convs]


@router.get("/conversations/{conversation_id}", response_model=s.ConversationDetail,
            tags=["chat"])
def get_conversation(conversation_id: str, db: DB):
    conv = _get_conversation(db, conversation_id)
    base = _conv_out(db, conv)
    return s.ConversationDetail(**base.model_dump(),
                                messages=[message_out(db, m) for m in conv.messages])


@router.delete("/conversations/{conversation_id}", status_code=204, tags=["chat"])
def delete_conversation(conversation_id: str, db: DB):
    db.delete(_get_conversation(db, conversation_id))
    db.commit()
    return Response(status_code=204)


@router.post("/conversations/{conversation_id}/messages", response_model=s.AskResponse,
             tags=["chat"])
def ask(conversation_id: str, body: s.AskRequest, db: DB, c: C):
    """Ask the persona a question. Returns the validated answer with claims labelled
    direct / interpretation / general, source cards with timestamp links, and follow-ups.
    (Not streamed: claims are validated before anything is shown.)"""
    conv = _get_conversation(db, conversation_id)
    filters = None
    if body.filters:
        f = body.filters
        video_ids = set(f.video_ids) if f.video_ids else None
        if f.topics:
            tagged = videos_with_topics(db, conv.persona_id, f.topics)
            video_ids = tagged if video_ids is None else video_ids & tagged
            if not video_ids:
                video_ids = {NO_MATCH}  # nothing carries the topic → no evidence → abstain
        filters = SearchFilters(
            video_ids=frozenset(video_ids) if video_ids else None,
            languages=frozenset(f.languages) if f.languages else None,
            published_after=f.published_after, published_before=f.published_before)
    turn = c.chat.ask(db, conv, body.content, filters)
    return s.AskResponse(user_message=message_out(db, turn.user_message),
                         assistant_message=message_out(db, turn.assistant_message))


@router.get("/messages/{message_id}/evidence", tags=["chat"])
def message_evidence(message_id: str, db: DB):
    """Evidence inspector: the exact excerpts the model saw, every retrieval candidate with
    its dense/keyword ranks, the rewritten search query and validation flags."""
    m = db.get(Message, message_id)
    if not m or m.role != "assistant":
        raise NotFoundError("Assistant message", message_id)
    debug = json.loads(m.retrieval_debug or "{}")
    answer = json.loads(m.answer_json or "{}")
    calls = db.scalars(select(LLMCall).where(LLMCall.message_id == m.id)).all()
    return {
        "message_id": m.id,
        "search_query": m.search_query,
        "abstained": m.abstained,
        "flags": answer.get("flags", {}),
        "evidence_blocks": debug.get("evidence_blocks", []),
        "candidates": debug.get("candidates", []),
        "indexed_chunks": debug.get("indexed_chunks"),
        "llm_calls": [{"purpose": x.purpose, "model": x.model, "input_tokens": x.input_tokens,
                       "output_tokens": x.output_tokens, "cache_read_tokens": x.cache_read_tokens,
                       "cache_write_tokens": x.cache_write_tokens, "latency_ms": x.latency_ms,
                       "cost_usd": x.cost_usd, "status": x.status} for x in calls],
    }


# ---- retrieval tools -----------------------------------------------------------------
@router.get("/personas/{persona_id}/search", tags=["retrieval"])
def search(persona_id: str, db: DB, c: C, q: Annotated[str, Query(min_length=1, max_length=500)],
           k: Annotated[int, Query(ge=1, le=20)] = 6):
    """Retrieval only (no LLM, no cost): see which excerpts a question would retrieve.
    The main tool for debugging retrieval quality."""
    c.ingestion.get_persona(db, persona_id)
    result = c.retriever.retrieve(db, persona_id, q, top_k=k)
    return {**result.debug(), "evidence_blocks": [e.to_dict() for e in result.evidence]}


@router.post("/personas/{persona_id}/reindex", tags=["retrieval"])
def reindex(persona_id: str, db: DB, c: C):
    """Re-chunk and re-embed all transcripts of a persona (e.g. after changing the
    embedding model or chunk settings). Runs synchronously."""
    c.ingestion.get_persona(db, persona_id)
    return c.indexer.reindex_persona(db, persona_id)


@router.get("/stats/usage", tags=["system"])
def usage_stats(db: DB, persona_id: str | None = None):
    """Tokens, latency and estimated cost per purpose and model."""
    q = select(LLMCall.purpose, LLMCall.model, func.count(LLMCall.id),
               func.sum(LLMCall.input_tokens), func.sum(LLMCall.output_tokens),
               func.sum(LLMCall.cache_read_tokens), func.avg(LLMCall.latency_ms),
               func.sum(LLMCall.cost_usd)).group_by(LLMCall.purpose, LLMCall.model)
    if persona_id:
        q = q.where(LLMCall.persona_id == persona_id)
    rows = db.execute(q).all()
    items = [{"purpose": r[0], "model": r[1], "calls": r[2], "input_tokens": r[3] or 0,
              "output_tokens": r[4] or 0, "cache_read_tokens": r[5] or 0,
              "avg_latency_ms": round(r[6] or 0), "cost_usd": round(r[7] or 0, 6)} for r in rows]
    mq = select(func.count(Message.id)).where(Message.role == "assistant")
    if persona_id:
        mq = mq.join(Conversation).where(Conversation.persona_id == persona_id)
    answers = db.scalar(mq) or 0
    total = sum(i["cost_usd"] for i in items)
    return {"by_model": items, "total_cost_usd": round(total, 6),
            "assistant_messages": answers,
            "avg_cost_per_answer_usd": round(total / answers, 6) if answers else None}
