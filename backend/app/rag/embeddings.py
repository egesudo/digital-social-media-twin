"""Embedding models behind one small interface.

- FastEmbedEmbedder: local multilingual model via ONNX Runtime (no PyTorch, works on
  Windows CPU). One TR/EN vector space → a Turkish question can find an English passage.
- HashingEmbedder: deterministic, dependency-free *lexical* fallback (character n-gram
  feature hashing). Used by tests and when the real model can't be downloaded. It is NOT
  semantic — only use it to develop offline.

All vectors are L2-normalised float32, so cosine similarity == dot product.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from typing import Protocol

import numpy as np

from ..config import Settings
from ..errors import AppError, ErrorCode
from .text import fold

log = logging.getLogger(__name__)


class Embedder(Protocol):
    name: str  # stored with every chunk; a model change requires re-indexing

    def embed_passages(self, texts: list[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


def l2_normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class HashingEmbedder:
    def __init__(self, dim: int = 512):
        self.dim = dim
        self.name = f"hashing-char3-{dim}"
        self.loaded = True  # nothing to download

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for word in fold(text).split():
            w = f" {word} "
            for k in range(len(w) - 2):
                h = int.from_bytes(hashlib.blake2b(w[k:k + 3].encode(), digest_size=4).digest(),
                                   "little")
                v[h % self.dim] += 1.0
        return v

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return l2_normalize(np.stack([self._vec(t) for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return l2_normalize(self._vec(text))


class FastEmbedEmbedder:
    """Lazily loads the model on first use (first run downloads it into data/models)."""

    def __init__(self, model_name: str, cache_dir: str, query_prefix: str = "",
                 passage_prefix: str = "", threads: int | None = None, batch_size: int = 16):
        self.name = model_name
        self._cache_dir = cache_dir
        self._query_prefix = query_prefix
        self._passage_prefix = passage_prefix
        self._threads = threads
        self._batch_size = batch_size
        self._model = None
        self._lock = threading.Lock()  # one inference at a time: worker + API share it

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:  # pragma: no cover - dependency missing
                raise AppError(ErrorCode.EMBEDDING_ERROR, "fastembed is not installed") from exc
            log.info("loading embedding model %s (first run downloads it)…", self.name)
            try:
                self._model = TextEmbedding(model_name=self.name, cache_dir=self._cache_dir,
                                            threads=self._threads)
            except Exception as exc:  # noqa: BLE001 - download/ONNX errors vary widely
                raise AppError(ErrorCode.EMBEDDING_ERROR,
                               f"Could not load embedding model {self.name}: "
                               f"{type(exc).__name__}: {str(exc)[:300]}") from exc
        return self._model

    def _embed(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            model = self._load()
            # We add the prefixes ourselves: fastembed's embed() passes text through as-is.
            vectors = list(model.embed(texts, batch_size=self._batch_size))
        return l2_normalize(np.stack(vectors))

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        return self._embed([self._passage_prefix + t for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([self._query_prefix + text])[0]


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedding_backend == "hashing":
        return HashingEmbedder()
    if settings.embedding_backend == "fastembed":
        settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
        return FastEmbedEmbedder(settings.embedding_model, str(settings.model_cache_dir),
                                 settings.embedding_query_prefix,
                                 settings.embedding_passage_prefix, settings.embedding_threads)
    raise ValueError(f"Unknown EMBEDDING_BACKEND '{settings.embedding_backend}'")
