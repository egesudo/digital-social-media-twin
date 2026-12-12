"""Provider contracts and the unified raw transcript format.

Every transcript provider (youtube-transcript-api, uploaded SRT/VTT, Whisper later,
a licensed API later) returns a `RawTranscript`. The processing pipeline only ever sees
this type, so providers can be added or swapped without touching anything downstream.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class RawSegment:
    text: str
    start: float
    duration: float  # may overlap the next segment; normalised later


@dataclass(frozen=True)
class TrackInfo:
    language_code: str
    language_name: str
    is_generated: bool


@dataclass
class RawTranscript:
    video_id: str           # provider-level id (YouTube id, or file hash for uploads)
    language_code: str
    language_name: str
    is_generated: bool
    provider: str           # e.g. "youtube_transcript_api"
    source_type: str        # e.g. "youtube_caption", "uploaded_subtitle"
    segments: list[RawSegment] = field(default_factory=list)
    available_tracks: list[TrackInfo] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> RawTranscript:
        return cls(
            video_id=d["video_id"], language_code=d["language_code"],
            language_name=d.get("language_name", ""), is_generated=d["is_generated"],
            provider=d["provider"], source_type=d["source_type"],
            segments=[RawSegment(**s) for s in d.get("segments", [])],
            available_tracks=[TrackInfo(**t) for t in d.get("available_tracks", [])],
        )


@dataclass
class VideoMetadata:
    video_id: str
    title: str = ""
    channel_title: str = ""
    description: str = ""
    published_at: datetime | None = None
    duration_s: int | None = None
    thumbnail_url: str | None = None
    default_language: str | None = None


@dataclass
class ChannelInfo:
    channel_id: str
    title: str
    uploads_playlist_id: str
    thumbnail_url: str | None = None


@runtime_checkable
class TranscriptProvider(Protocol):
    name: str
    source_type: str

    def fetch(self, video_id: str, languages: list[str]) -> RawTranscript:
        """Return the best transcript for `languages` (priority order).
        Raises AppError with a provider-independent ErrorCode on failure."""
        ...


class VideoMetadataProvider(Protocol):
    def get_video(self, video_id: str) -> VideoMetadata: ...
