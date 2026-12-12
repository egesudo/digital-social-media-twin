"""ORM models.

Phase 2: personas, sources, videos, transcripts, segments, ingestion jobs.
Phase 3: chunks (+ FTS5 keyword index, see rag/keyword_index.py), conversations,
messages, citations, llm_calls.
Phase 4.5: sync state on sources, topic labels + summary on videos.
Every content row carries `persona_id` (directly or via its video) so the knowledge
bases of different personas never mix.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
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
    PROCESSED = "processed"     # transcript stored & cleaned, not yet searchable
    INDEXED = "indexed"         # chunked + embedded + keyword-indexed → usable in chat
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
    allow_general_knowledge: Mapped[bool] = mapped_column(Boolean, default=True)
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
    # Phase 4.5: background re-sync (channel sources only)
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_status: Mapped[str | None] = mapped_column(String(40))  # "ok" or an ErrorCode
    last_sync_error: Mapped[str | None] = mapped_column(Text)
    last_sync_new: Mapped[int] = mapped_column(Integer, default=0)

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
    # Phase 4.5: AI-generated labels (never shown as the creator's own words)
    summary: Mapped[str | None] = mapped_column(Text)
    topics_json: Mapped[str | None] = mapped_column(Text)  # JSON list of labels
    classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    classify_model: Mapped[str | None] = mapped_column(String(64))
    classify_attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    persona: Mapped[Persona] = relationship(back_populates="videos")
    source: Mapped[Source | None] = relationship(back_populates="videos")
    transcripts: Mapped[list[Transcript]] = relationship(back_populates="video",
                                                         cascade="all, delete-orphan")

    @property
    def topics(self) -> list[str]:
        if not self.topics_json:
            return []
        try:
            data = json.loads(self.topics_json)
        except ValueError:
            return []
        return [str(t) for t in data] if isinstance(data, list) else []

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


# ---- Phase 3: retrieval & chat --------------------------------------------------------
class Chunk(Base):
    """Retrieval unit: consecutive segments of one transcript (≈45–90 s of speech)."""

    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    persona_id: Mapped[str] = mapped_column(ForeignKey("personas.id", ondelete="CASCADE"),
                                            index=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    transcript_id: Mapped[str] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    seg_start_idx: Mapped[int] = mapped_column(Integer)
    seg_end_idx: Mapped[int] = mapped_column(Integer)  # inclusive
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    token_estimate: Mapped[int] = mapped_column(Integer)
    language_code: Mapped[str] = mapped_column(String(16))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)  # float32, L2-normalised
    embedding_model: Mapped[str | None] = mapped_column(String(120))

    video: Mapped[Video] = relationship()


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    persona_id: Mapped[str] = mapped_column(ForeignKey("personas.id", ondelete="CASCADE"),
                                            index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    messages: Mapped[list[Message]] = relationship(back_populates="conversation",
                                                   cascade="all, delete-orphan",
                                                   order_by="Message.created_at")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)     # display text (assistant: built from claims)
    answer_json: Mapped[str | None] = mapped_column(Text)      # validated structured answer
    abstained: Mapped[bool] = mapped_column(Boolean, default=False)
    language: Mapped[str | None] = mapped_column(String(8))
    search_query: Mapped[str | None] = mapped_column(Text)     # after follow-up rewriting
    retrieval_debug: Mapped[str | None] = mapped_column(Text)  # evidence inspector data
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    citations: Mapped[list[Citation]] = relationship(back_populates="message",
                                                     cascade="all, delete-orphan")


class Citation(Base):
    __tablename__ = "citations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"),
                                            index=True)
    claim_index: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[str] = mapped_column(String(8))  # "S1".. as shown to the model
    # SET NULL: re-indexing replaces chunks; the citation keeps its copied evidence.
    chunk_id: Mapped[str | None] = mapped_column(ForeignKey("chunks.id", ondelete="SET NULL"))
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"))
    label: Mapped[str] = mapped_column(String(16))
    excerpt: Mapped[str] = mapped_column(Text, default="")
    excerpt_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)

    message: Mapped[Message] = relationship(back_populates="citations")


class LLMCall(Base):
    """One row per model request: the raw material for latency / token / cost monitoring."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"),
                                                   index=True)
    persona_id: Mapped[str | None] = mapped_column(String(32), index=True)
    purpose: Mapped[str] = mapped_column(String(32))  # answer | rewrite | classify
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="ok")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
