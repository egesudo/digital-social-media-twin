"""Background agent (Phase 4.5): keeps every persona's knowledge base up to date.

Once a minute (`scheduler_tick_seconds`) it:
1. re-syncs channel sources that are due (every `sync_interval_hours`, default daily):
   new uploads are added and queued for the ingestion worker;
2. labels a small batch of indexed, unlabelled videos with topics + a summary.

It is deliberately a plain, deterministic loop, not an LLM deciding what to do: what to
fetch and when is fully predictable, quota use is bounded, and Claude is only called for
the narrow labelling task. Work happens only while the server runs; a sync that was missed
while the computer was off runs on the first tick after start-up.
"""

from __future__ import annotations

import logging
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..db.models import Source, SourceType, utcnow
from ..errors import AppError
from ..rag.classify import Classifier, ClassifyOutcome
from .service import IngestionService
from .worker import IngestionWorker

log = logging.getLogger(__name__)


class SyncScheduler:
    def __init__(self, session_factory: sessionmaker[Session], service: IngestionService,
                 worker: IngestionWorker, classifier: Classifier, settings: Settings):
        self._sf = session_factory
        self._service = service
        self._worker = worker
        self._classifier = classifier
        self._settings = settings
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- lifecycle ---------------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="sync-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        # First tick after one interval, so start-up stays fast.
        while not self._stop.wait(self._settings.scheduler_tick_seconds):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the scheduler must never die
                log.exception("scheduler tick crashed")

    # ---- one round ---------------------------------------------------------------
    def tick(self) -> dict:
        synced = self.sync_due_sources() if self._settings.sync_enabled else 0
        with self._sf() as db:
            outcome = self._classifier.run_pending(db) if self._classifier.enabled \
                else ClassifyOutcome()
        return {"synced": synced, "classified": outcome.classified}

    def sync_due_sources(self) -> int:
        with self._sf() as db:
            now = utcnow()
            due = [s.id for s in db.scalars(select(Source).where(
                Source.type == SourceType.YOUTUBE_CHANNEL, Source.sync_enabled.is_(True)))
                if self._service.sync_due(s, now)]
        if due and not self._service.data_api.available:
            log.info("%d channel(s) due for sync, but no YouTube API key is set", len(due))
        done = 0
        for source_id in due:
            if self._stop.is_set():
                break
            with self._sf() as db:
                source = db.get(Source, source_id)
                if source is None:
                    continue
                try:
                    result = self._service.sync_source(db, source)
                except AppError:
                    continue  # recorded on the source; next attempt after the interval
                if result.job is not None:
                    self._worker.submit(result.job.id)
                done += 1
        return done
