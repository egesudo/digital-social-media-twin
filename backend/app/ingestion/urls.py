"""YouTube URL parsing and video-ID extraction.

Pure functions, no network. Accepts what people actually paste:
  https://www.youtube.com/watch?v=ID&t=42s      youtu.be/ID?si=...
  m.youtube.com/watch?v=ID                       youtube.com/shorts/ID
  youtube.com/live/ID   /embed/ID   /v/ID         youtube-nocookie.com/embed/ID
  youtube.com/@handle(/videos)                    youtube.com/channel/UC...
  youtube.com/user/name   youtube.com/c/name      a bare 11-character video ID
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, unquote, urlparse

from ..errors import AppError, ErrorCode

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
# Handles: 3-30 chars, letters (incl. non-latin), digits, '_', '-', '.'
HANDLE_RE = re.compile(r"^[\w.-]{3,30}$", re.UNICODE)

YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
}
SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
VIDEO_PATH_PREFIXES = ("shorts", "live", "embed", "v", "e")
CHANNEL_SUBPAGES = {"videos", "shorts", "streams", "featured", "playlists", "about",
                    "community", "podcasts", "releases", ""}


@dataclass(frozen=True)
class ParsedYouTubeUrl:
    kind: Literal["video", "channel"]
    video_id: str | None = None
    channel_id: str | None = None  # UC...
    handle: str | None = None      # without '@'
    username: str | None = None    # legacy /user/<name>
    custom_name: str | None = None  # legacy /c/<name>
    start_seconds: int | None = None

    @property
    def canonical_url(self) -> str:
        if self.kind == "video":
            return f"https://www.youtube.com/watch?v={self.video_id}"
        if self.channel_id:
            return f"https://www.youtube.com/channel/{self.channel_id}"
        if self.handle:
            return f"https://www.youtube.com/@{self.handle}"
        if self.username:
            return f"https://www.youtube.com/user/{self.username}"
        return f"https://www.youtube.com/c/{self.custom_name}"

    @property
    def external_id(self) -> str:
        """Stable identifier used for source de-duplication."""
        if self.kind == "video":
            return self.video_id or ""
        return (self.channel_id or (f"@{self.handle}" if self.handle else None)
                or f"user:{self.username or self.custom_name}")


def _invalid(msg: str) -> AppError:
    return AppError(ErrorCode.INVALID_URL, msg)


def _parse_time(value: str | None) -> int | None:
    """'90', '90s', '1m30s', '1h2m3s' -> seconds."""
    if not value:
        return None
    if value.isdigit():
        return int(value)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", value)
    if not m or not any(m.groups()):
        return None
    h, mi, s = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mi * 60 + s


def _video(video_id: str, query: dict[str, list[str]]) -> ParsedYouTubeUrl:
    if not VIDEO_ID_RE.match(video_id):
        raise _invalid(f"'{video_id}' is not a valid YouTube video id")
    t = (query.get("t") or query.get("start") or [None])[0]
    return ParsedYouTubeUrl(kind="video", video_id=video_id, start_seconds=_parse_time(t))


def parse_youtube_url(raw: str) -> ParsedYouTubeUrl:
    text = (raw or "").strip()
    if not text:
        raise _invalid("URL is empty")

    # A bare video id is accepted as a convenience.
    if VIDEO_ID_RE.match(text):
        return ParsedYouTubeUrl(kind="video", video_id=text)

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        text = "https://" + text
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        raise _invalid("Only http(s) URLs are supported")

    host = (parsed.hostname or "").lower()
    query = parse_qs(parsed.query)
    parts = [unquote(p) for p in parsed.path.split("/") if p]

    if host in SHORT_HOSTS:
        if not parts:
            raise _invalid("youtu.be link has no video id")
        return _video(parts[0], query)

    if host not in YOUTUBE_HOSTS:
        raise AppError(ErrorCode.UNSUPPORTED_URL, f"'{host or text}' is not a YouTube URL")

    if not parts:
        raise _invalid("URL points to the YouTube home page, not a video or channel")

    head = parts[0]
    if head == "watch":
        vid = (query.get("v") or [None])[0]
        if not vid:
            raise _invalid("watch URL has no 'v' parameter")
        return _video(vid, query)

    if head in VIDEO_PATH_PREFIXES:
        if len(parts) < 2:
            raise _invalid(f"/{head}/ URL has no video id")
        return _video(parts[1], query)

    if head == "playlist":
        raise AppError(ErrorCode.UNSUPPORTED_URL,
                       "Playlist URLs are not supported yet; paste a video or channel URL")

    def _check_subpage() -> None:
        sub_idx = 2 if not head.startswith("@") else 1
        if len(parts) > sub_idx and parts[sub_idx].lower() not in CHANNEL_SUBPAGES:
            raise _invalid(f"Unrecognised channel sub-page '/{parts[sub_idx]}'")

    if head.startswith("@"):
        handle = head[1:]
        if not HANDLE_RE.match(handle):
            raise _invalid(f"'{head}' is not a valid channel handle")
        _check_subpage()
        return ParsedYouTubeUrl(kind="channel", handle=handle)

    if head == "channel" and len(parts) >= 2:
        if not CHANNEL_ID_RE.match(parts[1]):
            raise _invalid(f"'{parts[1]}' is not a valid channel id")
        _check_subpage()
        return ParsedYouTubeUrl(kind="channel", channel_id=parts[1])

    if head == "user" and len(parts) >= 2:
        _check_subpage()
        return ParsedYouTubeUrl(kind="channel", username=parts[1])

    if head == "c" and len(parts) >= 2:
        _check_subpage()
        return ParsedYouTubeUrl(kind="channel", custom_name=parts[1])

    raise AppError(ErrorCode.UNSUPPORTED_URL, f"Unrecognised YouTube URL path '/{head}'")


def youtube_timestamp_url(video_id: str, seconds: float) -> str:
    return f"https://www.youtube.com/watch?v={video_id}&t={int(seconds)}s"
