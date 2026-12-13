"""Hybrid retrieval + context assembly.

    query ─┬─ embed → dense top-N (cosine, persona matrix only)
           └─ BM25 top-N (FTS5, persona rows only)
           → Reciprocal Rank Fusion (k=60): score = Σ 1/(60 + rank)
           → metadata filters (video / language / date)
           → diversity: at most M chunks per video first, then fill
           → context assembly: merge neighbouring chunks of the same video,
             number them [S1], [S2]… and cut to the token budget

RRF uses ranks, not raw scores, so cosine similarities and BM25 scores (which live on
completely different scales) can be combined without calibration.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import Settings
from ..db.models import Chunk, Segment
from ..errors import AppError
from ..ingestion.urls import youtube_timestamp_url
from . import keyword_index
from .embeddings import Embedder
from .rerank import Reranker
from .text import estimate_tokens
from .vector_index import SearchFilters, VectorIndex, _naive

log = logging.getLogger(__name__)

RRF_K = 60
MERGE_GAP_S = 2.0  # chunks closer than this (same video) become one evidence block


@dataclass
class Candidate:
    chunk: Chunk
    dense_score: float | None = None
    dense_rank: int | None = None
    keyword_score: float | None = None
    keyword_rank: int | None = None
    rrf: float = 0.0
    rerank_score: float | None = None

    def debug(self) -> dict:
        return {"chunk_id": self.chunk.id, "video_id": self.chunk.video_id,
                "start": self.chunk.start_s, "end": self.chunk.end_s,
                "dense_score": None if self.dense_score is None else round(self.dense_score, 4),
                "dense_rank": self.dense_rank,
                "keyword_score": None if self.keyword_score is None else round(self.keyword_score, 4),
                "keyword_rank": self.keyword_rank, "rrf": round(self.rrf, 5),
                "rerank_score": (None if self.rerank_score is None
                                 else round(self.rerank_score, 4)),
                "preview": self.chunk.text[:160]}


@dataclass
class EvidenceBlock:
    sid: str
    chunk_ids: list[str]
    video_id: str
    youtube_video_id: str | None
    video_title: str
    published_at: datetime | None
    start: float
    end: float
    text: str
    language: str
    score: float
    rerank: float | None = None  # best cross-encoder score in the block (None: no reranker)

    @property
    def url(self) -> str | None:
        return (youtube_timestamp_url(self.youtube_video_id, self.start)
                if self.youtube_video_id else None)

    def to_dict(self) -> dict:
        return {"sid": self.sid, "chunk_ids": self.chunk_ids, "video_id": self.video_id,
                "youtube_video_id": self.youtube_video_id, "video_title": self.video_title,
                "published_at": self.published_at.isoformat() if self.published_at else None,
                "start": self.start, "end": self.end, "url": self.url, "text": self.text,
                "language": self.language, "score": round(self.score, 5),
                "rerank": None if self.rerank is None else round(self.rerank, 4)}


@dataclass
class RetrievalResult:
    query: str
    candidates: list[Candidate] = field(default_factory=list)  # all fused, best first
    selected: list[Candidate] = field(default_factory=list)
    evidence: list[EvidenceBlock] = field(default_factory=list)
    indexed_chunks: int = 0
    rerank_error: str | None = None

    @property
    def best_rerank(self) -> float | None:
        scores = [c.rerank_score for c in self.candidates if c.rerank_score is not None]
        return max(scores) if scores else None

    @property
    def best_dense(self) -> float:
        scores = [c.dense_score for c in self.candidates if c.dense_score is not None]
        return max(scores) if scores else 0.0

    def debug(self) -> dict:
        return {"query": self.query, "indexed_chunks": self.indexed_chunks,
                "rerank_error": self.rerank_error,
                "candidates": [c.debug() for c in self.candidates[:30]],
                "selected": [c.chunk.id for c in self.selected],
                "evidence": [{k: v for k, v in e.to_dict().items() if k != "text"}
                             for e in self.evidence]}


def _passes(chunk: Chunk, f: SearchFilters | None) -> bool:
    if f is None or f.empty:
        return True
    if f.video_ids and chunk.video_id not in f.video_ids:
        return False
    if f.languages and chunk.language_code.split("-")[0] not in f.languages:
        return False
    pub = _naive(chunk.published_at)
    if f.published_after and (pub is None or pub < _naive(f.published_after)):
        return False
    return not (f.published_before and (pub is None or pub > _naive(f.published_before)))


class Retriever:
    def __init__(self, settings: Settings, embedder: Embedder, vectors: VectorIndex,
                 reranker: Reranker | None = None):
        self.settings = settings
        self.embedder = embedder
        self.vectors = vectors
        self.reranker = reranker

    def _rerank(self, query: str, cands: list[Candidate], result: RetrievalResult
                ) -> list[Candidate]:
        """Reorder the top N by cross-encoder score; the rest keep their fused order. A
        reranker failure never fails the question: we fall back to the fused order."""
        n = self.settings.rerank_candidates
        if self.reranker is None or len(cands) < 2 or n < 2:
            return cands
        head, tail = cands[:n], cands[n:]
        try:
            scores = self.reranker.scores(
                query, [f"{c.chunk.video.title}\n{c.chunk.text}" for c in head])
        except AppError as exc:
            log.warning("reranking failed (%s); using fused order", exc.message)
            result.rerank_error = exc.code.value
            return cands
        for c, score in zip(head, scores, strict=True):
            c.rerank_score = score
        return sorted(head, key=lambda c: -(c.rerank_score or 0.0)) + tail

    def retrieve(self, db: Session, persona_id: str, query: str,
                 filters: SearchFilters | None = None, top_k: int | None = None) -> RetrievalResult:
        s = self.settings
        top_k = top_k or s.retrieval_top_k
        result = RetrievalResult(query=query, indexed_chunks=self.vectors.count(db, persona_id))
        if result.indexed_chunks == 0:
            return result

        dense = (self.vectors.search(db, persona_id, self.embedder.embed_query(query),
                                     s.retrieval_candidates, filters)
                 if s.retrieval_mode != "keyword" else [])
        keyword = (keyword_index.search(db, persona_id, query, s.retrieval_candidates * 2)
                   if s.retrieval_mode != "dense" else [])

        cands: dict[str, Candidate] = {}
        ids = {cid for cid, _ in dense} | {cid for cid, _ in keyword}
        chunks = {c.id: c for c in db.scalars(
            select(Chunk).where(Chunk.id.in_(ids), Chunk.persona_id == persona_id)
            .options(selectinload(Chunk.video)))}
        for rank, (cid, score) in enumerate(dense, 1):
            if cid in chunks:
                c = cands.setdefault(cid, Candidate(chunks[cid]))
                c.dense_score, c.dense_rank = score, rank
                c.rrf += 1.0 / (RRF_K + rank)
        kw_rank = 0
        for cid, score in keyword:
            if cid not in chunks or not _passes(chunks[cid], filters):
                continue
            kw_rank += 1
            if kw_rank > s.retrieval_candidates:
                break
            c = cands.setdefault(cid, Candidate(chunks[cid]))
            c.keyword_score, c.keyword_rank = score, kw_rank
            c.rrf += s.keyword_weight / (RRF_K + kw_rank)

        result.candidates = self._rerank(query, sorted(cands.values(), key=lambda c: -c.rrf),
                                         result)
        result.selected = self._diversify(result.candidates, top_k, s.retrieval_max_per_video)
        result.evidence = assemble_context(db, result.selected, s.context_token_budget)
        return result

    @staticmethod
    def _diversify(cands: list[Candidate], top_k: int, max_per_video: int) -> list[Candidate]:
        """Avoid one long video crowding out everything else, without starving a persona
        that only has one or two videos (second pass fills the remaining slots)."""
        chosen: list[Candidate] = []
        per_video: dict[str, int] = {}
        for c in cands:
            if len(chosen) >= top_k:
                break
            if per_video.get(c.chunk.video_id, 0) < max_per_video:
                chosen.append(c)
                per_video[c.chunk.video_id] = per_video.get(c.chunk.video_id, 0) + 1
        for c in cands:
            if len(chosen) >= top_k:
                break
            if c not in chosen:
                chosen.append(c)
        return chosen


def assemble_context(db: Session, selected: list[Candidate], token_budget: int
                     ) -> list[EvidenceBlock]:
    """Merge neighbouring chunks of the same video into one block (no duplicated overlap
    text, one citation instead of two), order by relevance, number, and fit the budget."""
    by_video: dict[str, list[Candidate]] = {}
    for c in selected:
        by_video.setdefault(c.chunk.video_id, []).append(c)

    groups: list[list[Candidate]] = []
    for cands in by_video.values():
        cands.sort(key=lambda c: c.chunk.start_s)
        current = [cands[0]]
        for c in cands[1:]:
            prev = current[-1].chunk
            same_transcript = c.chunk.transcript_id == prev.transcript_id
            if same_transcript and c.chunk.start_s <= prev.end_s + MERGE_GAP_S:
                current.append(c)
            else:
                groups.append(current)
                current = [c]
        groups.append(current)
    # most relevant first, in selection order (= reranked order when a reranker ran)
    position = {id(c): i for i, c in enumerate(selected)}
    groups.sort(key=lambda g: min(position[id(c)] for c in g))

    blocks: list[EvidenceBlock] = []
    used = 0
    for group in groups:
        first, last = group[0].chunk, max(group, key=lambda c: c.chunk.seg_end_idx).chunk
        if len(group) == 1:
            body = first.text
        else:
            segs = db.scalars(select(Segment.text).where(
                Segment.transcript_id == first.transcript_id,
                Segment.idx.between(first.seg_start_idx, last.seg_end_idx))
                .order_by(Segment.idx)).all()
            body = " ".join(segs)
        cost = estimate_tokens(body) + 40  # + header line
        if blocks and used + cost > token_budget:
            continue  # a smaller, less relevant block may still fit
        if not blocks and cost > token_budget:
            body = body[: token_budget * 3]  # pathological single block: truncate
        used += cost
        video = first.video
        blocks.append(EvidenceBlock(
            sid=f"S{len(blocks) + 1}", chunk_ids=[c.chunk.id for c in group],
            video_id=video.id, youtube_video_id=video.youtube_video_id,
            video_title=video.title, published_at=video.published_at,
            start=first.start_s, end=max(c.chunk.end_s for c in group), text=body,
            language=first.language_code, score=max(c.rrf for c in group),
            rerank=max((c.rerank_score for c in group if c.rerank_score is not None),
                       default=None)))
    return blocks
