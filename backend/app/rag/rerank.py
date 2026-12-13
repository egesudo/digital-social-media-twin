"""Cross-encoder reranking of retrieval candidates (Phase 5).

A cross-encoder reads the question and a passage *together*, so it judges relevance far
better than comparing two separately computed embeddings, but it is too slow to run over
a whole library. So: dense search proposes candidates, the reranker reorders the top N.

On the Phase 5 eval set, BAAI/bge-reranker-v2-m3-int8 over the top 20 raised context
recall 0.944 → 1.000 and hit@1 0.762 → 0.905 for ~2 s of CPU per question.
Set RERANK_MODEL= (empty) to turn it off on slow machines.
"""

from __future__ import annotations

import logging
import threading
from typing import Protocol

from ..config import Settings
from ..errors import AppError, ErrorCode

log = logging.getLogger(__name__)


class Reranker(Protocol):
    name: str

    def scores(self, query: str, passages: list[str]) -> list[float]: ...


class FastEmbedReranker:
    """Lazily loads the model on first use (first run downloads it into data/models)."""

    def __init__(self, model_name: str, cache_dir: str, threads: int | None = None):
        self.name = model_name
        self._cache_dir = cache_dir
        self._threads = threads
        self._model = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is None:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder
            except ImportError as exc:  # pragma: no cover - dependency missing
                raise AppError(ErrorCode.EMBEDDING_ERROR, "fastembed is not installed") from exc
            log.info("loading reranker %s (first run downloads it)…", self.name)
            try:
                self._model = TextCrossEncoder(model_name=self.name, cache_dir=self._cache_dir,
                                               threads=self._threads)
            except Exception as exc:  # noqa: BLE001 - download/ONNX errors vary widely
                raise AppError(ErrorCode.EMBEDDING_ERROR,
                               f"Could not load reranker {self.name}: "
                               f"{type(exc).__name__}: {str(exc)[:300]}") from exc
        return self._model

    def scores(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        with self._lock:
            return [float(s) for s in self._load().rerank(query, passages)]


def build_reranker(settings: Settings) -> Reranker | None:
    if not settings.rerank_model or settings.rerank_candidates < 2:
        return None
    settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
    return FastEmbedReranker(settings.rerank_model, str(settings.model_cache_dir),
                             settings.embedding_threads)
