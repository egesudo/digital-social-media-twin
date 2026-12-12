"""ORM models for Phase 2 (ingestion).

Phase 3 adds: chunks (+ FTS5), conversations, messages, citations, llm_calls.
Every content row carries `persona_id` (directly or via its video) so the knowledge
bases of different personas never mix.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class SourceType(StrEnum):
    YOUTUBE_CHANNEL = "youtube_channel"
    YOUTUBE_VIDEO = "youtube_video"
    SUBTITLE_FILE = "subtitle_file"


class VideoStatus(StrEnum):
    DISCOVERED = "discovered"   # known, not yet requested
    QUEUED = "queued"
    FETCHING = "fetching"
    PROCESSED = "processed"     # transcript stored & cleaned (Phase 3 adds INDEXED)
    FAILED = "failed"


class PermissionStatus(StrEnum):
    UNVERIFIED = "unverified"        # fetched technically; no rights confirmed
    USER_ATTESTED = "user_attested"  # user confirmed they may use it
    VERIFIED = "verified"            # e.g. creator-authorized OAuth (future)
    REVOKED = "revoked"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"          # finished; individual videos may still have failed
    STOPPED = "stopped"              # aborted early (e.g. YouTube blocked us)
    FAILED = "failed"


class Persona(Base):
    __tablename__ = "personas"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    avatar_path: Mapped[str | None] = mapped_column(String(255))
    languages: Mapped[str] = mapped_column(String(64), default="tr,en")  # priority order
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    sources: Mapped[list[Source]] = relationship(back_populates="persona",
                                                 cascade="all, delete-orphan")
    videos: Mapped[list[Video]] = relationship(back_populates="persona",
                                               cascade="all, delete-orphan")

    @property
    def language_list(self) -> list[str]:
        return [c for c in self.languages.split(",") if c]


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("persona_id", "type", "external_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    persona_id: Mapped[str] = mapped_column(ForeignKey("personas.id", ondelete="CASCADE"),
                                            index=True)
    type: Mapped[str] = mapped_column(String(32))
    url: Mapped[str | None] = mapped_column(String(500))
    external_id: Mapped[str] = mapped_column(String(128))  # channel id / video id / file hash
    title: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    persona: Mapped[Persona] = relationship(back_populates="sources")
    videos: Mapped[list[Video]] = relationship(back_populates="source")


class Video(Base):
    __tablename__ = "videos"
    # SQLite treats NULLs as distinct, so uploaded files without a YouTube id never collide.
    __table_args__ = (UniqueConstraint("persona_id", "youtube_video_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    persona_id: Mapped[str] = mapped_column(ForeignKey("personas.id", ondelete="CASCADE"),
                                            index=True)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    youtube_video_id: Mapped[str | None] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    channel_title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None] = mapped_column(Integer)
    thumbnail_url: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default=VideoStatus.DISCOVERED, index=True)
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    persona: Mapped[Persona] = relationship(back_populates="videos")
    source: Mapped[Source | None] = relationship(back_populates="videos")
    transcripts: Mapped[list[Transcript]] = relationship(back_populates="video",
                                                         cascade="all, delete-orphan")

    @property
    def url(self) -> str | None:
        if self.youtube_video_id:
            return f"https://www.youtube.com/watch?v={self.youtube_video_id}"
        return None


class Transcript(Base):
    __tablename__ = "transcripts"
    __table_args__ = (UniqueConstraint("video_id", "language_code", "provider"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    language_code: Mapped[str] = mapped_column(String(16))
    language_name: Mapped[str] = mapped_column(String(64), default="")
    detected_language: Mapped[str | None] = mapped_column(String(8))
    is_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    provider: Mapped[str] = mapped_column(String(40))
    source_type: Mapped[str] = mapped_column(String(40))
    permission_status: Mapped[str] = mapped_column(String(20), default=PermissionStatus.UNVERIFIED)
    content_hash: Mapped[str] = mapped_column(String(64))
    raw_json: Mapped[str] = mapped_column(Text)  # provider output → re-process without re-fetch
    stats_json: Mapped[str] = mapped_column(Text, default="{}")
    processing_status: Mapped[str] = mapped_column(String(20), default="completed")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    video: Mapped[Video] = relationship(back_populates="transcripts")
    segments: Mapped[list[Segment]] = relationship(back_populates="transcript",
                                                   cascade="all, delete-orphan",
                                                   order_by="Segment.idx")


class Segment(Base):
    __tablename__ = "segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transcript_id: Mapped[str] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"),
                                               index=True)
    idx: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)

    transcript: Mapped[Transcript] = relationship(back_populates="segments")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    persona_id: Mapped[str] = mapped_column(ForeignKey("personas.id", ondelete="CASCADE"),
                                            index=True)
    kind: Mapped[str] = mapped_column(String(32), default="fetch_transcripts")
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.QUEUED, index=True)
    video_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    succeeded: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
