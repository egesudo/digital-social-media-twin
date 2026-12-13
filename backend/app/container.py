"""Wires settings, DB, providers and RAG components together. Built once per app; tests
build their own with fakes (dependency injection without a framework)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .db import migrate
from .db.base import Base, make_engine, make_session_factory
from .ingestion.providers.base import TranscriptProvider
from .ingestion.providers.youtube_data_api import (
    OEmbedClient,
    VideoMetadataResolver,
    YouTubeDataApiClient,
)
from .ingestion.providers.youtube_transcript import YouTubeTranscriptApiProvider
from .ingestion.scheduler import SyncScheduler
from .ingestion.service import IngestionService
from .ingestion.worker import IngestionWorker
from .llm.base import LLMClient
from .llm.claude import ClaudeClient
from .llm.ollama import OllamaClient
from .llm.router import LLMRouter
from .rag import keyword_index
from .rag.chat import ChatService
from .rag.classify import Classifier
from .rag.embeddings import Embedder, build_embedder
from .rag.indexing import IndexingService
from .rag.rerank import Reranker, build_reranker
from .rag.retrieval import Retriever
from .rag.vector_index import VectorIndex


@dataclass
class Container:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    ingestion: IngestionService
    worker: IngestionWorker
    embedder: Embedder
    vectors: VectorIndex
    indexer: IndexingService
    retriever: Retriever
    llm: LLMClient
    chat: ChatService
    classifier: Classifier
    scheduler: SyncScheduler


def build_container(settings: Settings, *, transcript_provider: TranscriptProvider | None = None,
                    http_client: httpx.Client | None = None, sleep=None,
                    embedder: Embedder | None = None, llm: LLMClient | None = None,
                    reranker: Reranker | None = None) -> Container:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)  # Alembic migrations replace this before PostgreSQL
    migrate.upgrade(engine)
    keyword_index.ensure_schema(engine)
    sf = make_session_factory(engine)

    key = settings.youtube_api_key.get_secret_value() if settings.youtube_api_key else None
    data_api = YouTubeDataApiClient(key, client=http_client)
    metadata = VideoMetadataResolver(data_api, OEmbedClient(client=http_client))
    ingestion = IngestionService(settings, transcript_provider or YouTubeTranscriptApiProvider(),
                                 data_api, metadata)

    embedder = embedder or build_embedder(settings)
    vectors = VectorIndex(embedder.name)
    indexer = IndexingService(settings, embedder, vectors)
    ingestion.indexer = indexer
    retriever = Retriever(settings, embedder, vectors,
                          reranker if reranker is not None else build_reranker(settings))

    if llm is None:
        api_key = (settings.anthropic_api_key.get_secret_value()
                   if settings.anthropic_api_key else None)
        claude = ClaudeClient(api_key, timeout=settings.llm_timeout_seconds,
                              max_retries=settings.llm_max_retries,
                              enable_fallbacks=settings.llm_fallbacks)
        ollama = OllamaClient(settings.ollama_url, settings.ollama_model,
                              timeout=settings.ollama_timeout_seconds,
                              num_ctx=settings.ollama_num_ctx)
        llm = LLMRouter(settings.llm_provider, claude, ollama)
    chat = ChatService(settings, retriever, llm)

    worker = IngestionWorker(sf, ingestion, settings, **({"sleep": sleep} if sleep else {}))
    classifier = Classifier(settings, llm)
    scheduler = SyncScheduler(sf, ingestion, worker, classifier, settings)
    return Container(settings, engine, sf, ingestion, worker, embedder, vectors, indexer,
                     retriever, llm, chat, classifier, scheduler)
