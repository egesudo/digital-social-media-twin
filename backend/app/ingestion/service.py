"""Ingestion use-cases: adding sources, storing transcripts, building jobs.

The API layer calls these; the background worker calls `store_transcript` and then
`index_if_enabled` (Phase 3: chunk + embed so the transcript becomes searchable).
All methods take an explicit SQLAlchemy Session (no hidden globals) so they are easy to
test and safe to call from the worker thread.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import (
    IngestionJob,
    PermissionStatus,
    Persona,
    Segment,
    Source,
    SourceType,
    Transcript,
    Video,
    VideoStatus,
    utcnow,
)
from ..errors import AppError, ErrorCode, NotFoundError
from .pipeline import ProcessedTranscript, process
from .providers.base import RawTranscript, TranscriptProvider, VideoMetadata
from .providers.subtitle_file import SubtitleFileProvider
from .providers.youtube_data_api import VideoMetadataResolver, YouTubeDataApiClient
from .urls import parse_youtube_url

log = logging.getLogger(__name__)

# Which transcript represents a video when several exist (lower = preferred).
_PROVIDER_RANK = {"subtitle_file": 0, "youtube_transcript_api": 1}


@dataclass
class AddSourceResult:
    source: Source
    kind: str
    added: list[Video] = field(default_factory=list)
    already_present: list[Video] = field(default_factory=list)
    skipped_unavailable: int = 0


@dataclass
class SyncResult:
    source: Source
    new_videos: list[Video] = field(default_factory=list)
    job: IngestionJob | None = None


# Failed videos worth trying again on the next sync (transient causes only; a video that
# simply has no transcript is not retried every day).
_RESYNC_RETRY_CODES = {ErrorCode.BLOCKED.value, ErrorCode.NETWORK.value}


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes even for timezone=True columns; they are stored as UTC.
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def primary_transcript(video: Video) -> Transcript | None:
    if not video.transcripts:
        return None
    return min(video.transcripts,
               key=lambda t: (_PROVIDER_RANK.get(t.provider, 9), t.is_generated))


class IngestionService:
    def __init__(self, settings: Settings, transcript_provider: TranscriptProvider,
                 data_api: YouTubeDataApiClient, metadata: VideoMetadataResolver,
                 subtitle_provider: SubtitleFileProvider | None = None):
        self.settings = settings
        self.transcript_provider = transcript_provider
        self.data_api = data_api
        self.metadata = metadata
        self.subtitles = subtitle_provider or SubtitleFileProvider()
        # Set by the container (Phase 3). Kept optional so ingestion works on its own.
        self.indexer = None
        # Manual "check now" and the scheduler must not sync the same channel at once.
        self._sync_lock = threading.Lock()

    def index_if_enabled(self, db: Session, video: Video) -> None:
        """After a transcript is stored/changed: chunk + embed it so chat can use it."""
        if self.indexer is not None:
            self.indexer.try_index_video(db, video)

    # ---- lookups -----------------------------------------------------------------
    @staticmethod
    def get_persona(db: Session, persona_id: str) -> Persona:
        persona = db.get(Persona, persona_id)
        if not persona:
            raise NotFoundError("Persona", persona_id)
        return persona

    @staticmethod
    def get_video(db: Session, video_id: str) -> Video:
        video = db.get(Video, video_id)
        if not video:
            raise NotFoundError("Video", video_id)
        return video

    # ---- sources -----------------------------------------------------------------
    def _get_or_create_source(self, db: Session, persona: Persona, type_: str, external_id: str,
                              url: str | None, title: str) -> Source:
        src = db.scalar(select(Source).where(Source.persona_id == persona.id,
                                             Source.type == type_,
                                             Source.external_id == external_id))
        if src is None:
            src = Source(persona_id=persona.id, type=type_, external_id=external_id,
                         url=url, title=title)
            db.add(src)
            db.flush()
        return src

    def _upsert_video(self, db: Session, persona: Persona, source: Source,
                      meta: VideoMetadata) -> tuple[Video, bool]:
        """Returns (video, created). Duplicate guard: one row per (persona, youtube id)."""
        existing = db.scalar(select(Video).where(Video.persona_id == persona.id,
                                                 Video.youtube_video_id == meta.video_id))
        if existing:
            return existing, False
        video = Video(persona_id=persona.id, source_id=source.id, youtube_video_id=meta.video_id,
                      title=meta.title or meta.video_id, channel_title=meta.channel_title,
                      description=meta.description, published_at=meta.published_at,
                      duration_s=meta.duration_s, thumbnail_url=meta.thumbnail_url,
                      status=VideoStatus.DISCOVERED)
        db.add(video)
        db.flush()
        return video, True

    def add_url_source(self, db: Session, persona: Persona, url: str,
                       max_videos: int | None = None) -> AddSourceResult:
        ref = parse_youtube_url(url)

        if ref.kind == "video":
            meta = self.metadata.get_video(ref.video_id)
            source = self._get_or_create_source(db, persona, SourceType.YOUTUBE_VIDEO,
                                                ref.external_id, ref.canonical_url, meta.title)
            video, created = self._upsert_video(db, persona, source, meta)
            result = AddSourceResult(source=source, kind="video")
            (result.added if created else result.already_present).append(video)
        else:
            limit = min(max_videos or self.settings.max_channel_videos, 500)
            channel, metas = self.data_api.list_channel_videos(ref, limit)
            source = self._get_or_create_source(db, persona, SourceType.YOUTUBE_CHANNEL,
                                                channel.channel_id, ref.canonical_url,
                                                channel.title)
            self._mark_synced(source, len([m for m in metas if not self._known(db, persona, m)]))
            result = AddSourceResult(source=source, kind="channel")
            for meta in metas:
                video, created = self._upsert_video(db, persona, source, meta)
                (result.added if created else result.already_present).append(video)

        db.commit()
        log.info("source added persona=%s kind=%s new=%d existing=%d", persona.id, result.kind,
                 len(result.added), len(result.already_present))
        return result

    # ---- background re-sync (Phase 4.5) ---------------------------------------------
    @staticmethod
    def _known(db: Session, persona: Persona, meta: VideoMetadata) -> bool:
        return db.scalar(select(Video.id).where(Video.persona_id == persona.id,
                                                Video.youtube_video_id == meta.video_id)) is not None

    def _mark_synced(self, source: Source, new: int, status: str = "ok",
                     error: str | None = None) -> None:
        now = utcnow()
        if status == "ok":
            source.last_synced_at = now
            source.last_sync_new = new
        source.last_sync_status, source.last_sync_error = status, error
        source.next_sync_at = now + timedelta(hours=self.settings.sync_interval_hours)

    def sync_due(self, source: Source, now: datetime | None = None) -> bool:
        if source.type != SourceType.YOUTUBE_CHANNEL or not source.sync_enabled:
            return False
        now = now or utcnow()
        if source.next_sync_at is not None:
            return _aware(source.next_sync_at) <= now
        last = _aware(source.last_synced_at)
        return last is None or last + timedelta(hours=self.settings.sync_interval_hours) <= now

    def sync_source(self, db: Session, source: Source) -> SyncResult:
        """Re-list a channel's uploads (newest first, up to `max_channel_videos`), add the
        new ones and queue every video still waiting for a transcript. Quota: about one
        unit per 50 listed videos plus one per 50 *new* videos (metadata is fetched only
        for ids we do not have yet).

        The outcome is stored on the source; errors are recorded and then re-raised so a
        manual "check now" can show them."""
        if source.type != SourceType.YOUTUBE_CHANNEL:
            raise AppError(ErrorCode.CONFLICT, "Only channel sources can be synced", http_status=409)
        with self._sync_lock:
            persona = source.persona
            try:
                ref = parse_youtube_url(f"https://www.youtube.com/channel/{source.external_id}")
                channel = self.data_api.resolve_channel(ref)
                limit = min(self.settings.max_channel_videos, 500)
                ids = self.data_api.list_playlist_video_ids(channel.uploads_playlist_id, limit)
                known = set(db.scalars(select(Video.youtube_video_id).where(
                    Video.persona_id == persona.id, Video.youtube_video_id.in_(ids))))
                fresh = [i for i in ids if i not in known]
                metas = self.data_api.get_videos(fresh) if fresh else []
            except AppError as exc:
                db.rollback()
                self._mark_synced(source, 0, exc.code.value, exc.message[:500])
                db.commit()
                log.warning("sync source=%s failed: %s", source.id, exc.code)
                raise

            if channel.title:
                source.title = channel.title
            result = SyncResult(source=source)
            for meta in metas:
                video, created = self._upsert_video(db, persona, source, meta)
                if created:
                    result.new_videos.append(video)
            self._mark_synced(source, len(result.new_videos))
            db.commit()

            waiting = [v.id for v in db.scalars(select(Video).where(
                Video.source_id == source.id, Video.youtube_video_id.is_not(None)))
                if v.status == VideoStatus.DISCOVERED
                or (v.status == VideoStatus.FAILED and v.error_code in _RESYNC_RETRY_CODES)]
            if waiting:
                result.job = self.create_ingest_job(db, persona, waiting)
            log.info("sync source=%s: %d listed, %d new, %d queued", source.id, len(ids),
                     len(result.new_videos), len(waiting))
            return result

    def add_subtitle_upload(self, db: Session, persona: Persona, data: bytes, *, filename: str,
                            language_code: str, title: str = "", youtube_url: str | None = None,
                            rights_confirmed: bool = False) -> Video:
        """Uploads are processed synchronously: no network, and files are small."""
        yt_id = parse_youtube_url(youtube_url).video_id if youtube_url else None
        if youtube_url and yt_id is None:
            raise AppError(ErrorCode.INVALID_URL, "youtube_url must point to a single video")
        raw = self.subtitles.parse(data, language_code=language_code, video_id=yt_id,
                                   filename=filename)

        source = self._get_or_create_source(db, persona, SourceType.SUBTITLE_FILE, raw.video_id,
                                            youtube_url, title or filename)
        video = None
        if yt_id:
            video = db.scalar(select(Video).where(Video.persona_id == persona.id,
                                                  Video.youtube_video_id == yt_id))
        if video is None:
            video = Video(persona_id=persona.id, source_id=source.id, youtube_video_id=yt_id,
                          title=title or filename or raw.video_id, status=VideoStatus.DISCOVERED,
                          thumbnail_url=(f"https://i.ytimg.com/vi/{yt_id}/mqdefault.jpg"
                                         if yt_id else None))
            db.add(video)
            db.flush()
        elif title:
            video.title = title

        permission = (PermissionStatus.USER_ATTESTED if rights_confirmed
                      else PermissionStatus.UNVERIFIED)
        self.store_transcript(db, video, raw, permission)
        db.flush()
        self.index_if_enabled(db, video)
        db.commit()
        return video

    # ---- transcripts -------------------------------------------------------------
    def store_transcript(self, db: Session, video: Video, raw: RawTranscript,
                         permission: str) -> Transcript:
        """Process + persist. Idempotent: an identical re-fetch (same content hash) is a no-op."""
        processed: ProcessedTranscript = process(raw)
        if not processed.segments:
            raise AppError(ErrorCode.NO_TRANSCRIPT, "Transcript is empty after cleaning")

        existing = db.scalar(select(Transcript).where(
            Transcript.video_id == video.id, Transcript.language_code == raw.language_code,
            Transcript.provider == raw.provider))
        if existing and existing.content_hash == processed.content_hash:
            existing.fetched_at = utcnow()
            existing.permission_status = permission
            self._mark_processed(video)
            log.info("transcript unchanged video=%s (hash match) — kept existing", video.id)
            return existing
        if existing:
            db.delete(existing)
            db.flush()

        transcript = Transcript(
            video_id=video.id, language_code=raw.language_code, language_name=raw.language_name,
            detected_language=processed.detected_language, is_generated=raw.is_generated,
            provider=raw.provider, source_type=raw.source_type, permission_status=permission,
            content_hash=processed.content_hash, raw_json=json.dumps(raw.to_dict()),
            stats_json=json.dumps(processed.stats), processing_status="completed",
        )
        transcript.segments = [Segment(idx=i, start_s=s.start, end_s=s.end, text=s.text)
                               for i, s in enumerate(processed.segments)]
        video.classified_at = None  # new text → topic labels are re-generated
        video.classify_attempts = 0
        db.add(transcript)
        db.flush()
        db.refresh(video)
        self._mark_processed(video)
        if processed.stats.get("language_mismatch"):
            log.warning("video=%s provider says %s but text looks like %s", video.id,
                        raw.language_code, processed.detected_language)
        return transcript

    @staticmethod
    def _mark_processed(video: Video) -> None:
        video.status = VideoStatus.PROCESSED
        video.error_code = None
        video.error_detail = None

    def reprocess_video(self, db: Session, video: Video) -> Video:
        """Re-run the pipeline from stored raw provider output — no network needed.
        Useful after improving cleaning/dedup rules."""
        if not video.transcripts:
            raise AppError(ErrorCode.NO_TRANSCRIPT, "Video has no stored transcript to reprocess")
        for t in list(video.transcripts):
            raw = RawTranscript.from_dict(json.loads(t.raw_json))
            processed = process(raw)
            t.segments = [Segment(idx=i, start_s=s.start, end_s=s.end, text=s.text)
                          for i, s in enumerate(processed.segments)]
            t.content_hash = processed.content_hash
            t.detected_language = processed.detected_language
            t.stats_json = json.dumps(processed.stats)
        self._mark_processed(video)
        db.flush()
        self.index_if_enabled(db, video)
        db.commit()
        return video

    # ---- jobs --------------------------------------------------------------------
    def create_ingest_job(self, db: Session, persona: Persona, video_ids: list[str] | None,
                          retry_failed: bool = True) -> IngestionJob:
        wanted = {VideoStatus.DISCOVERED} | ({VideoStatus.FAILED} if retry_failed else set())
        q = select(Video).where(Video.persona_id == persona.id,
                                Video.youtube_video_id.is_not(None))
        if video_ids is not None:
            q = q.where(Video.id.in_(video_ids))  # ids of other personas are silently excluded
        else:
            q = q.where(Video.status.in_(wanted))
        videos = [v for v in db.scalars(q.order_by(Video.published_at.desc().nulls_last()))
                  if v.status not in (VideoStatus.QUEUED, VideoStatus.FETCHING)]
        if not videos:
            raise AppError(ErrorCode.CONFLICT, "No videos to ingest (already processed or queued?)",
                           http_status=409)
        for v in videos:
            v.status = VideoStatus.QUEUED
            v.error_code = v.error_detail = None
        job = IngestionJob(persona_id=persona.id, video_ids_json=json.dumps([v.id for v in videos]),
                           total=len(videos))
        db.add(job)
        db.commit()
        return job

    # ---- output format -----------------------------------------------------------
    @staticmethod
    def unified_transcript(video: Video) -> dict:
        """The project's unified transcript format (see docs/ARCHITECTURE.md §3C)."""
        t = primary_transcript(video)
        if t is None:
            raise AppError(ErrorCode.NO_TRANSCRIPT, "Video has no transcript yet", http_status=404)
        return {
            "persona_id": video.persona_id,
            "video_id": video.id,
            "youtube_video_id": video.youtube_video_id,
            "video_title": video.title,
            "video_url": video.url,
            "published_at": video.published_at.isoformat() if video.published_at else None,
            "language": t.language_code,
            "detected_language": t.detected_language,
            "is_generated": t.is_generated,
            "segments": [{"text": s.text, "start": s.start_s, "end": s.end_s} for s in t.segments],
            "source_type": t.source_type,
            "provider": t.provider,
            "permission_status": t.permission_status,
            "processing_status": t.processing_status,
            "stats": json.loads(t.stats_json or "{}"),
            "available_transcripts": [
                {"language": x.language_code, "provider": x.provider, "is_generated": x.is_generated}
                for x in video.transcripts
            ],
        }
