"""Adapter for `youtube-transcript-api` (v1.2.x, instance API).

Verified against the library source (v1.2.6):
- `YouTubeTranscriptApi().list(video_id)` -> iterable TranscriptList of `Transcript`
  objects (`language`, `language_code`, `is_generated`, `.fetch()`).
- `Transcript.fetch()` -> FetchedTranscript, iterable of snippets {text, start, duration}.
- Instances are NOT thread-safe -> we create one per fetch.
- Network failures (DNS/proxy/timeouts) surface as raw `requests` exceptions, not as
  `CouldNotRetrieveTranscript`, so both are handled here.

POLICY NOTE: this library reads YouTube's undocumented internal endpoints. It is used as
an experimentation / personal-use provider; transcripts it returns are stored with
permission_status="unverified".
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

import requests
from youtube_transcript_api import (
    AgeRestricted,
    CouldNotRetrieveTranscript,
    InvalidVideoId,
    IpBlocked,
    NoTranscriptFound,
    PoTokenRequired,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
    VideoUnplayable,
    YouTubeDataUnparsable,
    YouTubeRequestFailed,
    YouTubeTranscriptApi,
)

from ...errors import AppError, ErrorCode
from .base import RawSegment, RawTranscript, TrackInfo

log = logging.getLogger(__name__)

# Order matters: subclasses before their parents.
_ERROR_MAP: list[tuple[type[Exception], ErrorCode]] = [
    (IpBlocked, ErrorCode.BLOCKED),
    (RequestBlocked, ErrorCode.BLOCKED),
    (PoTokenRequired, ErrorCode.BLOCKED),
    (AgeRestricted, ErrorCode.AGE_RESTRICTED),
    (NoTranscriptFound, ErrorCode.NO_TRANSCRIPT),
    (TranscriptsDisabled, ErrorCode.NO_TRANSCRIPT),
    (InvalidVideoId, ErrorCode.VIDEO_UNAVAILABLE),
    (VideoUnavailable, ErrorCode.VIDEO_UNAVAILABLE),
    (VideoUnplayable, ErrorCode.VIDEO_UNAVAILABLE),
    (YouTubeDataUnparsable, ErrorCode.PARSE_ERROR),
    (YouTubeRequestFailed, ErrorCode.NETWORK),
]


def map_exception(exc: Exception) -> AppError:
    """Translate a library / network exception into our AppError."""
    if isinstance(exc, AppError):
        return exc
    for exc_type, code in _ERROR_MAP:
        if isinstance(exc, exc_type):
            # First line of the library message is enough; full text is very long.
            first_line = next((ln for ln in str(exc).splitlines() if ln.strip()), "")
            return AppError(code, f"{type(exc).__name__}: {first_line}"[:500])
    if isinstance(exc, CouldNotRetrieveTranscript):
        return AppError(ErrorCode.UPSTREAM_ERROR, f"{type(exc).__name__}"[:500])
    if isinstance(exc, requests.exceptions.RequestException):
        return AppError(ErrorCode.NETWORK, f"{type(exc).__name__}: {str(exc)[:300]}")
    return AppError(ErrorCode.INTERNAL, f"{type(exc).__name__}: {str(exc)[:300]}")


def _lang_matches(track_code: str, wanted: str) -> bool:
    """'en' matches 'en', 'en-US', 'en-GB'. 'en-US' matches only 'en-US'."""
    track_code, wanted = track_code.lower(), wanted.lower()
    return track_code == wanted or ("-" not in wanted and track_code.split("-")[0] == wanted)


def choose_track(tracks: Iterable[Any], languages: list[str]) -> Any | None:
    """Pick the best transcript track.

    Priority: manually created in any wanted language (in priority order), then
    auto-generated in any wanted language. We never machine-translate: a translation
    would put words in the person's mouth that they did not say.
    """
    tracks = list(tracks)
    for generated in (False, True):
        for lang in languages:
            exact = [t for t in tracks if t.is_generated == generated
                     and t.language_code.lower() == lang.lower()]
            loose = [t for t in tracks if t.is_generated == generated
                     and _lang_matches(t.language_code, lang)]
            if exact or loose:
                return (exact or loose)[0]
    return None


class YouTubeTranscriptApiProvider:
    name = "youtube_transcript_api"
    source_type = "youtube_caption"

    def __init__(self, api_factory: Callable[[], Any] = YouTubeTranscriptApi):
        # Injected for tests; one instance per call because the library isn't thread-safe.
        self._api_factory = api_factory

    def fetch(self, video_id: str, languages: list[str]) -> RawTranscript:
        try:
            api = self._api_factory()
            tracks = list(api.list(video_id))
            available = [TrackInfo(t.language_code, t.language, t.is_generated) for t in tracks]
            track = choose_track(tracks, languages)
            if track is None:
                have = ", ".join(f"{t.language_code}{'(auto)' if t.is_generated else ''}"
                                 for t in available) or "none"
                raise AppError(ErrorCode.NO_TRANSCRIPT,
                               f"No transcript in {languages}; available: {have}",
                               details={"available": [t.__dict__ for t in available]})
            fetched = track.fetch()
            segments = [RawSegment(text=s.text, start=float(s.start), duration=float(s.duration))
                        for s in fetched]
        except Exception as exc:  # noqa: BLE001 - everything is mapped to our codes
            err = map_exception(exc)
            log.info("transcript fetch failed video=%s code=%s", video_id, err.code)
            raise err from exc

        log.info("transcript fetched video=%s lang=%s generated=%s segments=%d",
                 video_id, track.language_code, track.is_generated, len(segments))
        return RawTranscript(
            video_id=video_id,
            language_code=track.language_code,
            language_name=track.language,
            is_generated=track.is_generated,
            provider=self.name,
            source_type=self.source_type,
            segments=segments,
            available_tracks=available,
        )
