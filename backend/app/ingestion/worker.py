"""Background ingestion worker: one daemon thread consuming job ids from a queue.

Why a single thread (not a pool):
- youtube-transcript-api instances are not thread-safe, and YouTube rate-limits;
  sequential, throttled fetching is both safer and more polite.
- SQLite has a single writer anyway.
Jobs are persisted in the DB, so queued/running jobs are recovered after a restart.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..db.models import IngestionJob, JobStatus, PermissionStatus, Video, VideoStatus, utcnow
from ..errors import BATCH_STOPPING, AppError, ErrorCode
from .service import IngestionService

log = logging.getLogger(__name__)
_STOP = object()


class IngestionWorker:
    def __init__(self, session_factory: sessionmaker[Session], service: IngestionService,
                 settings: Settings, sleep: Callable[[float], None] = time.sleep):
        self._sf = session_factory
        self._service = service
        self._settings = settings
        self._sleep = sleep
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    # ---- lifecycle ---------------------------------------------------------------
    def start(self) -> None:
        self.recover()
        self._thread = threading.Thread(target=self._loop, name="ingestion-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._thread and self._thread.is_alive():
            self._queue.put(_STOP)
            self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def submit(self, job_id: str) -> None:
        self._queue.put(job_id)

    def recover(self) -> list[str]:
        """Re-queue jobs interrupted by a shutdown/crash."""
        with self._sf() as db:
            jobs = db.scalars(select(IngestionJob).where(
                IngestionJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))).all()
            for job in jobs:
                job.status = JobStatus.QUEUED
            # A video caught mid-fetch goes back to the queue.
            for v in db.scalars(select(Video).where(Video.status == VideoStatus.FETCHING)):
                v.status = VideoStatus.QUEUED
            db.commit()
            ids = [j.id for j in jobs]
        for jid in ids:
            self.submit(jid)
        if ids:
            log.info("recovered %d unfinished ingestion job(s)", len(ids))
        return ids

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            try:
                self.run_job(item)
            except Exception:  # noqa: BLE001 - the worker must never die
                log.exception("ingestion job %s crashed", item)

    # ---- job execution -----------------------------------------------------------
    def _fetch_with_retry(self, youtube_id: str, languages: list[str]):
        attempts = max(1, self._settings.network_retries)
        for attempt in range(attempts):
            try:
                return self._service.transcript_provider.fetch(youtube_id, languages)
            except AppError as exc:
                if not exc.retryable or attempt == attempts - 1:
                    raise
                backoff = 2 ** attempt
                log.info("retrying %s in %ss after %s", youtube_id, backoff, exc.code)
                self._sleep(backoff)
        raise AssertionError("unreachable")  # pragma: no cover

    def run_job(self, job_id: str) -> None:
        with self._sf() as db:
            job = db.get(IngestionJob, job_id)
            if job is None or job.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
                return
            job.status, job.started_at = JobStatus.RUNNING, utcnow()
            db.commit()
            persona = self._service.get_persona(db, job.persona_id)
            languages = persona.language_list or self._settings.language_list
            video_ids: list[str] = json.loads(job.video_ids_json)

            for i, vid in enumerate(video_ids):
                video = db.get(Video, vid)
                if video is None or video.status != VideoStatus.QUEUED:
                    job.done += 1  # deleted or changed meanwhile
                    db.commit()
                    continue

                video.status = VideoStatus.FETCHING
                db.commit()
                try:
                    raw = self._fetch_with_retry(video.youtube_video_id, languages)
                    self._service.store_transcript(db, video, raw, PermissionStatus.UNVERIFIED)
                    db.flush()
                    # An embedding failure keeps the transcript (status "processed" + error
                    # code); the video can be re-indexed later without re-fetching.
                    self._service.index_if_enabled(db, video)
                    job.succeeded += 1
                except AppError as exc:
                    db.rollback()
                    video = db.get(Video, vid)
                    video.status, video.error_code = VideoStatus.FAILED, exc.code.value
                    video.error_detail = exc.message
                    job = db.get(IngestionJob, job_id)
                    job.failed += 1
                    if exc.code in BATCH_STOPPING:
                        job.done += 1
                        self._stop_batch(db, job, video_ids[i + 1:], exc)
                        return
                except Exception as exc:  # noqa: BLE001
                    log.exception("unexpected error ingesting video %s", vid)
                    db.rollback()
                    video = db.get(Video, vid)
                    video.status, video.error_code = VideoStatus.FAILED, ErrorCode.INTERNAL.value
                    video.error_detail = f"{type(exc).__name__}: {exc}"[:500]
                    job = db.get(IngestionJob, job_id)
                    job.failed += 1
                job.done += 1
                db.commit()
                if i < len(video_ids) - 1 and self._settings.fetch_delay_seconds > 0:
                    self._sleep(self._settings.fetch_delay_seconds)

            job.status, job.finished_at = JobStatus.COMPLETED, utcnow()
            db.commit()
            log.info("job %s finished: %d ok, %d failed", job_id, job.succeeded, job.failed)

    @staticmethod
    def _stop_batch(db: Session, job: IngestionJob, remaining: list[str], exc: AppError) -> None:
        """YouTube is blocking us: don't burn through the rest of the batch. Put remaining
        videos back to 'discovered' so the user can retry later."""
        for vid in remaining:
            v = db.get(Video, vid)
            if v and v.status == VideoStatus.QUEUED:
                v.status = VideoStatus.DISCOVERED
        job.status, job.finished_at = JobStatus.STOPPED, utcnow()
        job.error = f"{exc.code}: {exc.message}"
        db.commit()
        log.warning("job %s stopped early: %s (%d videos returned to queue)", job.id, exc.code,
                    len(remaining))
