"""Wires settings, DB and providers together. Built once per app; tests build their own
with fake providers (dependency injection without a framework)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .db.base import Base, make_engine, make_session_factory
from .ingestion.providers.base import TranscriptProvider
from .ingestion.providers.youtube_data_api import (
    OEmbedClient,
    VideoMetadataResolver,
    YouTubeDataApiClient,
)
from .ingestion.providers.youtube_transcript import YouTubeTranscriptApiProvider
from .ingestion.service import IngestionService
from .ingestion.worker import IngestionWorker


@dataclass
class Container:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    ingestion: IngestionService
    worker: IngestionWorker


def build_container(settings: Settings, *, transcript_provider: TranscriptProvider | None = None,
                    http_client: httpx.Client | None = None, sleep=None) -> Container:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)  # Alembic migrations replace this before PostgreSQL
    sf = make_session_factory(engine)

    key = settings.youtube_api_key.get_secret_value() if settings.youtube_api_key else None
    data_api = YouTubeDataApiClient(key, client=http_client)
    metadata = VideoMetadataResolver(data_api, OEmbedClient(client=http_client))
    service = IngestionService(settings, transcript_provider or YouTubeTranscriptApiProvider(),
                               data_api, metadata)
    worker = IngestionWorker(sf, service, settings, **({"sleep": sleep} if sleep else {}))
    return Container(settings, engine, sf, service, worker)
