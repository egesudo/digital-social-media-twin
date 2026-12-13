"""Pydantic request/response models = the API contract."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

# SQLite hands back naive datetimes (stored as UTC). Mark them as UTC so browsers do not
# read them as local time.
UtcDateTime = Annotated[datetime, AfterValidator(
    lambda d: d.replace(tzinfo=UTC) if d.tzinfo is None else d)]

LANG_RE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")


def _check_langs(v: list[str] | None) -> list[str] | None:
    if v is None:
        return v
    if not v:
        raise ValueError("at least one language is required")
    for code in v:
        if not LANG_RE.match(code):
            raise ValueError(f"invalid language code '{code}' (use e.g. 'tr', 'en')")
    return list(dict.fromkeys(v))  # de-dup, keep order


class PersonaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    languages: list[str] = Field(default_factory=lambda: ["tr", "en"])
    allow_general_knowledge: bool = True

    _v = field_validator("languages")(_check_langs)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class PersonaUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    languages: list[str] | None = None
    allow_general_knowledge: bool | None = None

    _v = field_validator("languages")(_check_langs)


class PersonaStats(BaseModel):
    videos_total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    segments_total: int = 0
    chunks_total: int = 0
    sources_total: int = 0


class PersonaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    avatar_url: str | None = None
    languages: list[str]
    allow_general_knowledge: bool = True
    created_at: UtcDateTime
    updated_at: UtcDateTime
    last_used_at: UtcDateTime | None
    stats: PersonaStats = Field(default_factory=PersonaStats)


class SourceCreate(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    max_videos: int | None = Field(default=None, ge=1, le=500)


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    persona_id: str
    type: str
    url: str | None
    external_id: str
    title: str
    created_at: UtcDateTime
    last_synced_at: UtcDateTime | None
    # Phase 4.5: background re-sync (channel sources)
    sync_enabled: bool = True
    next_sync_at: UtcDateTime | None = None
    last_sync_status: str | None = None
    last_sync_error: str | None = None
    last_sync_new: int = 0
    video_count: int = 0


class SourceUpdate(BaseModel):
    sync_enabled: bool | None = None


class VideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    persona_id: str
    source_id: str | None
    youtube_video_id: str | None
    url: str | None
    title: str
    channel_title: str
    published_at: UtcDateTime | None
    duration_s: int | None
    thumbnail_url: str | None
    status: str
    error_code: str | None
    error_detail: str | None
    updated_at: UtcDateTime
    summary: str | None = None        # model-written, or a verbatim excerpt (free mode)
    topics: list[str] = Field(default_factory=list)
    classify_model: str | None = None  # "keywords" = free labels; summary is a quote


class TopicOut(BaseModel):
    label: str
    videos: int


class AddSourceOut(BaseModel):
    source: SourceOut
    kind: str
    added: list[VideoOut]
    already_present: list[VideoOut]


class IngestRequest(BaseModel):
    video_ids: list[str] | None = Field(
        default=None, description="Video ids to fetch. Omit to fetch every discovered video.")
    retry_failed: bool = True


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    persona_id: str
    kind: str
    status: str
    total: int
    done: int
    succeeded: int
    failed: int
    error: str | None
    created_at: UtcDateTime
    started_at: UtcDateTime | None
    finished_at: UtcDateTime | None


class SyncOut(BaseModel):
    source: SourceOut
    new_videos: int
    job: JobOut | None = None


class HealthOut(BaseModel):
    status: str
    version: str
    worker_alive: bool
    youtube_api_key_configured: bool
    llm_key_configured: bool
    transcript_languages: list[str]
    embedding_model: str
    answer_model: str
    scheduler_alive: bool = False
    auto_sync: bool = False
    sync_interval_hours: float = 24.0
    topic_labels: bool = False
    answer_engine: str = "none"        # none (free excerpts) | ollama (free, local) | claude
    answer_engine_ready: bool = True


# ---- Phase 3: chat -----------------------------------------------------------------
class ConversationCreate(BaseModel):
    title: str = Field(default="", max_length=200)


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    persona_id: str
    title: str
    created_at: UtcDateTime
    updated_at: UtcDateTime
    message_count: int = 0


class ChatFilters(BaseModel):
    video_ids: list[str] | None = None
    topics: list[str] | None = Field(default=None, max_length=10,
                                     description="Only videos labelled with any of these topics")
    languages: list[str] | None = None
    published_after: UtcDateTime | None = None
    published_before: UtcDateTime | None = None


class AskRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    filters: ChatFilters | None = None


class SourceRef(BaseModel):
    sid: str
    video_id: str
    youtube_video_id: str | None
    video_title: str
    url: str | None
    start: float
    end: float
    published_at: str | None = None
    excerpt: str = ""
    language: str | None = None


class ClaimOut(BaseModel):
    type: str
    text: str
    quote: str = ""
    quote_verified: bool = False
    source_ids: list[str] = Field(default_factory=list)


class MessageUsage(BaseModel):
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float | None = None


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    created_at: UtcDateTime
    language: str | None = None
    abstained: bool = False
    claims: list[ClaimOut] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    followups: list[str] = Field(default_factory=list)
    flags: dict[str, int] = Field(default_factory=dict)
    search_query: str | None = None
    latency_ms: int | None = None
    usage: MessageUsage | None = None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut] = Field(default_factory=list)


class AskResponse(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut
