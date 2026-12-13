"""YouTube Data API v3 client (official, documented API) for channel & video metadata.

Endpoints used (quota cost: 1 unit each per call):
  channels.list      part=snippet,contentDetails   id= | forHandle= | forUsername=
                     -> contentDetails.relatedPlaylists.uploads (the "uploads" playlist)
  playlistItems.list part=contentDetails           playlistId=, maxResults<=50, pageToken=
  videos.list        part=snippet,contentDetails   id=<up to 50 comma-separated ids>

Listing a 300-video channel costs ~1 + 6 + 6 = 13 units of the 10,000/day free quota.

NOTE: written from the documented API shape; the docs site could not be fetched from the
dev container, so the first run with a real key on the user's machine is the final check.
All HTTP goes through an injectable httpx.Client so tests run with mocked responses.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

import httpx

from ...errors import AppError, ErrorCode
from ..urls import ParsedYouTubeUrl
from .base import ChannelInfo, VideoMetadata

log = logging.getLogger(__name__)

API_BASE = "https://www.googleapis.com/youtube/v3"
OEMBED_URL = "https://www.youtube.com/oembed"
DURATION_RE = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$"
)


def parse_iso8601_duration(value: str | None) -> int | None:
    """'PT1H2M3S' -> 3723. 'P0D' (upcoming live) -> 0. Invalid -> None."""
    if not value:
        return None
    m = DURATION_RE.match(value)
    if not m:
        return None
    d, h, mi, s = (int(m[g]) if m[g] else 0 for g in ("d", "h", "m", "s"))
    return d * 86400 + h * 3600 + mi * 60 + s


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _best_thumbnail(snippet: dict) -> str | None:
    thumbs = snippet.get("thumbnails") or {}
    for key in ("medium", "high", "default", "standard", "maxres"):
        if key in thumbs and thumbs[key].get("url"):
            return thumbs[key]["url"]
    return None


class YouTubeDataApiClient:
    def __init__(self, api_key: str | None, client: httpx.Client | None = None):
        self._key = api_key
        self._client = client or httpx.Client(timeout=15.0)

    @property
    def available(self) -> bool:
        return bool(self._key)

    def set_key(self, api_key: str | None) -> None:
        self._key = api_key or None

    # ---- low level ---------------------------------------------------------------
    def _get(self, resource: str, params: dict) -> dict:
        if not self._key:
            raise AppError(ErrorCode.API_KEY_MISSING,
                           "YOUTUBE_API_KEY is not set; channel URLs need it", http_status=400)
        try:
            # The key goes in Google's documented X-Goog-Api-Key header, not the URL, so it
            # never lands in access logs, proxies or exception messages that print URLs.
            resp = self._client.get(f"{API_BASE}/{resource}", params=params,
                                    headers={"X-Goog-Api-Key": self._key})
        except httpx.HTTPError as exc:
            raise AppError(ErrorCode.NETWORK, f"{type(exc).__name__}: {exc}", http_status=502) from exc
        if resp.status_code == 200:
            return resp.json()
        raise self._map_error(resp)

    @staticmethod
    def _map_error(resp: httpx.Response) -> AppError:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        reasons = {e.get("reason") for e in err.get("errors", []) if isinstance(e, dict)}
        status_text = err.get("status", "")
        msg = err.get("message", resp.text[:200])
        if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
            return AppError(ErrorCode.QUOTA_EXCEEDED, msg, http_status=429)
        key_problem = "API key" in msg
        if ("keyInvalid" in reasons
                or ("badRequest" in reasons and key_problem)
                or (status_text == "INVALID_ARGUMENT" and key_problem)):
            return AppError(ErrorCode.API_KEY_INVALID, msg, http_status=400)
        if "accessNotConfigured" in reasons or "SERVICE_DISABLED" in str(err):
            return AppError(ErrorCode.API_KEY_INVALID,
                            "YouTube Data API v3 is not enabled for this key's Google Cloud project",
                            http_status=400)
        return AppError(ErrorCode.UPSTREAM_ERROR, f"HTTP {resp.status_code}: {msg}", http_status=502)

    # ---- channels ----------------------------------------------------------------
    def resolve_channel(self, ref: ParsedYouTubeUrl) -> ChannelInfo:
        params = {"part": "snippet,contentDetails", "maxResults": 1}
        if ref.channel_id:
            params["id"] = ref.channel_id
        elif ref.handle:
            params["forHandle"] = "@" + ref.handle
        elif ref.username:
            params["forUsername"] = ref.username
        elif ref.custom_name:
            # Legacy /c/ names have no API lookup; most channels now use the same handle.
            params["forHandle"] = "@" + ref.custom_name
        else:  # pragma: no cover - parser guarantees one of the above
            raise AppError(ErrorCode.INVALID_URL, "No channel reference")

        items = self._get("channels", params).get("items") or []
        if not items:
            raise AppError(ErrorCode.CHANNEL_NOT_FOUND,
                           f"Channel not found for {ref.canonical_url}", http_status=404)
        item = items[0]
        uploads = (item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"))
        if not uploads:
            raise AppError(ErrorCode.UPSTREAM_ERROR, "Channel has no uploads playlist")
        snippet = item.get("snippet", {})
        return ChannelInfo(channel_id=item["id"], title=snippet.get("title", ""),
                           uploads_playlist_id=uploads, thumbnail_url=_best_thumbnail(snippet))

    def list_playlist_video_ids(self, playlist_id: str, max_videos: int) -> list[str]:
        ids: list[str] = []
        page_token: str | None = None
        while len(ids) < max_videos:
            params = {"part": "contentDetails", "playlistId": playlist_id,
                      "maxResults": min(50, max_videos - len(ids))}
            if page_token:
                params["pageToken"] = page_token
            data = self._get("playlistItems", params)
            for item in data.get("items", []):
                vid = item.get("contentDetails", {}).get("videoId")
                if vid and vid not in ids:
                    ids.append(vid)
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return ids[:max_videos]

    # ---- videos ------------------------------------------------------------------
    def get_videos(self, video_ids: list[str]) -> list[VideoMetadata]:
        """Metadata for up to N ids (batched by 50). Private/deleted videos are simply
        absent from the API response, so the result can be shorter than the input."""
        out: list[VideoMetadata] = []
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i + 50]
            data = self._get("videos", {"part": "snippet,contentDetails", "id": ",".join(batch)})
            for item in data.get("items", []):
                sn = item.get("snippet", {})
                out.append(VideoMetadata(
                    video_id=item["id"],
                    title=sn.get("title", ""),
                    channel_title=sn.get("channelTitle", ""),
                    description=(sn.get("description") or "")[:5000],
                    published_at=_parse_dt(sn.get("publishedAt")),
                    duration_s=parse_iso8601_duration(item.get("contentDetails", {}).get("duration")),
                    thumbnail_url=_best_thumbnail(sn),
                    default_language=sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"),
                ))
        return out

    def list_channel_videos(self, ref: ParsedYouTubeUrl, max_videos: int
                            ) -> tuple[ChannelInfo, list[VideoMetadata]]:
        channel = self.resolve_channel(ref)
        ids = self.list_playlist_video_ids(channel.uploads_playlist_id, max_videos)
        videos = self.get_videos(ids)
        log.info("channel %s: %d ids listed, %d with metadata", channel.channel_id,
                 len(ids), len(videos))
        return channel, videos


class OEmbedClient:
    """Key-less fallback for a single video's title/author/thumbnail via YouTube's public
    oEmbed endpoint. No publish date or duration."""

    def __init__(self, client: httpx.Client | None = None):
        self._client = client or httpx.Client(timeout=10.0)

    def get_video(self, video_id: str) -> VideoMetadata | None:
        url = f"https://www.youtube.com/watch?v={video_id}"
        try:
            resp = self._client.get(OEMBED_URL, params={"url": url, "format": "json"})
        except httpx.HTTPError as exc:
            log.info("oembed failed video=%s: %s", video_id, type(exc).__name__)
            return None
        if resp.status_code != 200:
            return None
        d = resp.json()
        return VideoMetadata(video_id=video_id, title=d.get("title", ""),
                             channel_title=d.get("author_name", ""),
                             thumbnail_url=d.get("thumbnail_url"))


class VideoMetadataResolver:
    """Best available metadata for single videos: Data API if a key is set, else oEmbed,
    else a placeholder (ingestion never fails just because metadata is missing)."""

    def __init__(self, data_api: YouTubeDataApiClient, oembed: OEmbedClient):
        self.data_api = data_api
        self.oembed = oembed

    def get_video(self, video_id: str) -> VideoMetadata:
        if self.data_api.available:
            try:
                found = self.data_api.get_videos([video_id])
                if found:
                    return found[0]
            except AppError as exc:
                log.warning("Data API metadata failed (%s); falling back to oEmbed", exc.code)
        meta = self.oembed.get_video(video_id)
        return meta or VideoMetadata(video_id=video_id, title=video_id,
                                     thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg")
