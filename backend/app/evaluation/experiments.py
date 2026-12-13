"""Run retrieval evaluations over named configurations (free: no LLM calls).

Each configuration gets a fresh temporary database, so chunking and embedding settings
are applied for real. Loaded embedding models are shared between configurations.
"""

from __future__ import annotations

import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings
from ..container import build_container
from ..rag.embeddings import Embedder, build_embedder
from ..rag.rerank import Reranker, build_reranker
from .dataset import Dataset
from .harness import load_corpus
from .retrieval_eval import RetrievalCase, by_category, calibrate_gate, run_retrieval, summarize

EMBEDDERS = {
    "e5-large": {"embedding_backend": "fastembed",
                 "embedding_model": "intfloat/multilingual-e5-large",
                 "embedding_query_prefix": "query: ", "embedding_passage_prefix": "passage: "},
    "minilm": {"embedding_backend": "fastembed",
               "embedding_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
               "embedding_query_prefix": "", "embedding_passage_prefix": ""},
    "hashing": {"embedding_backend": "hashing"},
}


@dataclass
class RunResult:
    name: str
    overrides: dict
    chunks: int
    seconds: float
    summary: dict
    categories: dict
    gate: dict
    cases: list[RetrievalCase] = field(default_factory=list)


class ExperimentRunner:
    def __init__(self, ds: Dataset, data_dir: Path, base: dict | None = None):
        self.ds = ds
        self.data_dir = data_dir      # where data/models lives; the DB is always temporary
        self.base = base or {}
        self._embedders: dict[tuple, Embedder] = {}
        self._rerankers: dict[str, Reranker | None] = {}

    def settings(self, overrides: dict, db_path: Path) -> Settings:
        opts = {"data_dir": self.data_dir, "database_url": f"sqlite:///{db_path.as_posix()}",
                "start_worker": False, "sync_enabled": False, "classify_enabled": False,
                **EMBEDDERS["e5-large"], **self.base, **overrides}
        embedder = opts.pop("embedder", None)
        if embedder:
            opts.update(EMBEDDERS[embedder])
        return Settings(_env_file=None, **opts)

    def _embedder(self, s: Settings) -> Embedder:
        key = (s.embedding_backend, s.embedding_model, s.embedding_query_prefix,
               s.embedding_passage_prefix)
        if key not in self._embedders:
            self._embedders[key] = build_embedder(s)
        return self._embedders[key]

    def _reranker(self, s: Settings) -> Reranker | None:
        if s.rerank_model not in self._rerankers:
            self._rerankers[s.rerank_model] = build_reranker(s)
        return self._rerankers[s.rerank_model]

    def run(self, name: str, overrides: dict | None = None) -> RunResult:
        overrides = overrides or {}
        with tempfile.TemporaryDirectory(prefix="dst-eval-") as tmp:
            s = self.settings(overrides, Path(tmp) / "eval.db")
            c = build_container(s, embedder=self._embedder(s))
            c.retriever.reranker = self._reranker(s)  # None when RERANK_MODEL is empty
            try:
                t0 = time.perf_counter()
                loaded = load_corpus(c, self.ds)
                cases = run_retrieval(c, self.ds, loaded)
                secs = time.perf_counter() - t0
            finally:
                c.engine.dispose()
        return RunResult(name, overrides, loaded.chunks, round(secs, 1), summarize(cases),
                         by_category(cases), calibrate_gate(cases), cases)


# Grid used for Phase 5. Each row changes one thing against the production configuration
# so its effect is attributable. "before Phase 5" is the old default, for before/after.
NO_RERANK = {"rerank_model": ""}
GRID: list[tuple[str, dict]] = [
    ("production: dense + reranker", {}),
    ("before Phase 5: hybrid, no reranker", {"retrieval_mode": "hybrid", **NO_RERANK}),
    ("dense, no reranker", NO_RERANK),
    ("hybrid + reranker", {"retrieval_mode": "hybrid"}),
    ("rerank top 12 only", {"rerank_candidates": 12}),
    ("MiniLM embedder + reranker", {"embedder": "minilm"}),
    ("MiniLM embedder, no reranker", {"embedder": "minilm", **NO_RERANK}),
    ("chunks 80 words / 45 s", {"chunk_target_words": 80, "chunk_max_seconds": 45.0}),
    ("chunks 220 words / 120 s", {"chunk_target_words": 220, "chunk_max_seconds": 120.0}),
    ("top_k 4", {"retrieval_top_k": 4}),
    ("top_k 8", {"retrieval_top_k": 8}),
]
