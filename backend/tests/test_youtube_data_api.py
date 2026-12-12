"""YouTube Data API v3 client against mocked HTTP responses."""

import httpx
import pytest

from app.errors import AppError, ErrorCode
from app.ingestion.providers.youtube_data_api import (
    OEmbedClient,
    VideoMetadataResolver,
    YouTubeDataApiClient,
    parse_iso8601_duration,
)
from app.ingestion.urls import parse_youtube_url

from .conftest import MockHttp

CHAN = "UC_x5XG1OV2P6uZZ5FSM9Ttw"
UPLOADS = "UU_x5XG1OV2P6uZZ5FSM9Ttw"


def _video_item(vid, title="t", published="2024-03-01T10:00:00Z", duration="PT10M5S"):
    return {"id": vid, "snippet": {"title": title, "channelTitle": "Chan",
                                   "publishedAt": published, "description": "d",
                                   "defaultAudioLanguage": "tr",
                                   "thumbnails": {"medium": {"url": f"https://img/{vid}"}}},
            "contentDetails": {"duration": duration}}


@pytest.fixture
def yt():
    http = MockHttp()
    ids = [f"vid{i:08d}" for i in range(120)]

    http.on("/channels", lambda r: httpx.Response(200, json={"items": [{
        "id": CHAN, "snippet": {"title": "Test Channel", "thumbnails": {}},
        "contentDetails": {"relatedPlaylists": {"uploads": UPLOADS}}}]}))

    def playlist(r):
        start = int(r.url.params.get("pageToken") or 0)
        n = int(r.url.params["maxResults"])
        page = ids[start:start + n]
        body = {"items": [{"contentDetails": {"videoId": v}} for v in page]}
        if start + n < len(ids):
            body["nextPageToken"] = str(start + n)
        return httpx.Response(200, json=body)
    http.on("/playlistItems", playlist)

    def videos(r):
        requested = r.url.params["id"].split(",")
        assert len(requested) <= 50
        # pretend the second video is private → absent from response
        return httpx.Response(200, json={"items": [_video_item(v) for v in requested
                                                   if v != "vid00000001"]})
    http.on("/videos", videos)
    return http


def test_duration_parsing():
    assert parse_iso8601_duration("PT1H2M3S") == 3723
    assert parse_iso8601_duration("PT45S") == 45
    assert parse_iso8601_duration("P1DT1S") == 86401
    assert parse_iso8601_duration("P0D") == 0
    assert parse_iso8601_duration("garbage") is None
    assert parse_iso8601_duration(None) is None


def test_list_channel_videos_paginates_and_batches(yt):
    client = YouTubeDataApiClient("KEY", client=yt.client())
    channel, videos = client.list_channel_videos(parse_youtube_url("youtube.com/@test"), 120)
    assert channel.channel_id == CHAN and channel.uploads_playlist_id == UPLOADS
    assert len(videos) == 119  # one private video is skipped
    assert videos[0].duration_s == 605 and videos[0].default_language == "tr"
    assert videos[0].published_at.year == 2024
    playlist_calls = [r for r in yt.requests if r.url.path.endswith("/playlistItems")]
    video_calls = [r for r in yt.requests if r.url.path.endswith("/videos")]
    assert len(playlist_calls) == 3 and len(video_calls) == 3  # 50+50+20
    ch = next(r for r in yt.requests if r.url.path.endswith("/channels"))
    assert ch.url.params["forHandle"] == "@test"
    assert all(r.headers["X-Goog-Api-Key"] == "KEY" for r in yt.requests)
    assert all("key" not in r.url.params for r in yt.requests)


def test_max_videos_limits_requests(yt):
    client = YouTubeDataApiClient("KEY", client=yt.client())
    _, videos = client.list_channel_videos(parse_youtube_url(f"youtube.com/channel/{CHAN}"), 7)
    assert len(videos) == 6  # 7 ids minus the private one
    pl = [r for r in yt.requests if r.url.path.endswith("/playlistItems")]
    assert len(pl) == 1 and pl[0].url.params["maxResults"] == "7"


def test_missing_key():
    with pytest.raises(AppError) as ei:
        YouTubeDataApiClient(None).resolve_channel(parse_youtube_url("youtube.com/@x12"))
    assert ei.value.code == ErrorCode.API_KEY_MISSING


@pytest.mark.parametrize("status,body,code", [
    (403, {"error": {"code": 403, "message": "quota", "errors": [{"reason": "quotaExceeded"}]}},
     ErrorCode.QUOTA_EXCEEDED),
    (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                     "errors": [{"reason": "badRequest"}], "status": "INVALID_ARGUMENT"}},
     ErrorCode.API_KEY_INVALID),
    (400, {"error": {"errors": [{"reason": "keyInvalid"}], "message": "Bad key"}},
     ErrorCode.API_KEY_INVALID),
    (403, {"error": {"errors": [{"reason": "accessNotConfigured"}], "message": "not enabled"}},
     ErrorCode.API_KEY_INVALID),
    (500, {"error": {"message": "backend"}}, ErrorCode.UPSTREAM_ERROR),
])
def test_error_mapping(status, body, code):
    http = MockHttp()
    http.on("/channels", lambda r: httpx.Response(status, json=body))
    with pytest.raises(AppError) as ei:
        YouTubeDataApiClient("K", client=http.client()).resolve_channel(
            parse_youtube_url("youtube.com/@abc"))
    assert ei.value.code == code


def test_channel_not_found():
    http = MockHttp()
    http.on("/channels", lambda r: httpx.Response(200, json={"pageInfo": {"totalResults": 0}}))
    with pytest.raises(AppError) as ei:
        YouTubeDataApiClient("K", client=http.client()).resolve_channel(
            parse_youtube_url("youtube.com/@nobody"))
    assert ei.value.code == ErrorCode.CHANNEL_NOT_FOUND


def test_network_error():
    def boom(r):
        raise httpx.ConnectError("no route")
    http = MockHttp()
    http.on("/channels", boom)
    with pytest.raises(AppError) as ei:
        YouTubeDataApiClient("K", client=http.client()).resolve_channel(
            parse_youtube_url("youtube.com/@abc"))
    assert ei.value.code == ErrorCode.NETWORK


def test_resolver_falls_back_to_oembed_then_placeholder():
    http = MockHttp()
    http.on("/oembed", lambda r: httpx.Response(200, json={"title": "From oEmbed",
                                                           "author_name": "A"}))
    resolver = VideoMetadataResolver(YouTubeDataApiClient(None, http.client()),
                                     OEmbedClient(http.client()))
    assert resolver.get_video("dQw4w9WgXcQ").title == "From oEmbed"

    http.on("/oembed", lambda r: httpx.Response(401, text="Unauthorized"))
    meta = resolver.get_video("dQw4w9WgXcQ")
    assert meta.title == "dQw4w9WgXcQ" and "dQw4w9WgXcQ" in meta.thumbnail_url
