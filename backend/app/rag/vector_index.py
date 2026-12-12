"""Exact (brute-force) cosine search over one persona's chunk embeddings.

For the MVP scale (≤ ~50k chunks per persona) a numpy matrix product takes a few ms, so
an ANN library (FAISS, HNSW) would add a native dependency without a measurable gain.
Embeddings live in SQLite (chunks.embedding); this class keeps a per-persona in-memory
matrix cache that the indexer invalidates whenever that persona's chunks change.

Isolation: the cache key and the SQL filter are both the persona id — one persona's
vectors are never loaded into another persona's matrix.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Chunk


@dataclass
class _PersonaMatrix:
    chunk_ids: list[str]
    video_ids: np.ndarray
    languages: np.ndarray
    published: list[datetime | None]
    matrix: np.ndarray  # (n, dim)


@dataclass(frozen=True)
class SearchFilters:
    video_ids: frozenset[str] | None = None
    languages: frozenset[str] | None = None
    published_after: datetime | None = None
    published_before: datetime | None = None

    @property
    def empty(self) -> bool:
        return not (self.video_ids or self.languages or self.published_after
                    or self.published_before)


def _naive(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=None) if dt and dt.tzinfo else dt


class VectorIndex:
    def __init__(self, model_name: str):
        self.model_name = model_name
        self._cache: dict[str, _PersonaMatrix] = {}
        self._lock = threading.Lock()

    def invalidate(self, persona_id: str | None = None) -> None:
        with self._lock:
            if persona_id is None:
                self._cache.clear()
            else:
                self._cache.pop(persona_id, None)

    def _load(self, db: Session, persona_id: str) -> _PersonaMatrix | None:
        with self._lock:
            if persona_id in self._cache:
                return self._cache[persona_id]
        rows = db.execute(select(Chunk.id, Chunk.video_id, Chunk.language_code,
                                 Chunk.published_at, Chunk.embedding)
                          .where(Chunk.persona_id == persona_id,
                                 Chunk.embedding_model == self.model_name,
                                 Chunk.embedding.is_not(None))).all()
        if not rows:
            return None
        pm = _PersonaMatrix(
            chunk_ids=[r[0] for r in rows],
            video_ids=np.array([r[1] for r in rows]),
            languages=np.array([(r[2] or "").split("-")[0] for r in rows]),
            published=[_naive(r[3]) for r in rows],
            matrix=np.stack([np.frombuffer(r[4], dtype=np.float32) for r in rows]),
        )
        with self._lock:
            self._cache[persona_id] = pm
        return pm

    def count(self, db: Session, persona_id: str) -> int:
        pm = self._load(db, persona_id)
        return 0 if pm is None else len(pm.chunk_ids)

    def search(self, db: Session, persona_id: str, query_vec: np.ndarray, limit: int,
               filters: SearchFilters | None = None) -> list[tuple[str, float]]:
        pm = self._load(db, persona_id)
        if pm is None:
            return []
        scores = pm.matrix @ query_vec.astype(np.float32)
        if filters and not filters.empty:
            mask = np.ones(len(scores), dtype=bool)
            if filters.video_ids:
                mask &= np.isin(pm.video_ids, list(filters.video_ids))
            if filters.languages:
                mask &= np.isin(pm.languages, list(filters.languages))
            after, before = _naive(filters.published_after), _naive(filters.published_before)
            if after or before:
                mask &= np.array([p is not None and (not after or p >= after)
                                  and (not before or p <= before) for p in pm.published])
            scores = np.where(mask, scores, -np.inf)
        k = min(limit, len(scores))
        top = np.argpartition(-scores, k - 1)[:k] if k else []
        ranked = sorted(top, key=lambda i: -scores[i])
        return [(pm.chunk_ids[i], float(scores[i])) for i in ranked if np.isfinite(scores[i])]
