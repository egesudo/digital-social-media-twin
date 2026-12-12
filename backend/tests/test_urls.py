import pytest

from app.errors import AppError, ErrorCode
from app.ingestion.urls import parse_youtube_url, youtube_timestamp_url

VID = "dQw4w9WgXcQ"
CHAN = "UC_x5XG1OV2P6uZZ5FSM9Ttw"


@pytest.mark.parametrize("url", [
    f"https://www.youtube.com/watch?v={VID}",
    f"http://youtube.com/watch?v={VID}&list=PL123&index=2",
    f"www.youtube.com/watch?v={VID}",
    f"youtube.com/watch?feature=share&v={VID}",
    f"https://m.youtube.com/watch?v={VID}",
    f"https://music.youtube.com/watch?v={VID}",
    f"https://youtu.be/{VID}",
    f"https://youtu.be/{VID}?si=AbCdEf123",
    f"https://www.youtube.com/shorts/{VID}",
    f"https://www.youtube.com/live/{VID}?feature=share",
    f"https://www.youtube.com/embed/{VID}",
    f"https://www.youtube-nocookie.com/embed/{VID}",
    f"https://www.youtube.com/v/{VID}",
    f"  https://www.youtube.com/watch?v={VID}  ",
    VID,
])
def test_video_urls(url):
    r = parse_youtube_url(url)
    assert r.kind == "video"
    assert r.video_id == VID
    assert r.canonical_url == f"https://www.youtube.com/watch?v={VID}"


@pytest.mark.parametrize("url,seconds", [
    (f"https://youtu.be/{VID}?t=42", 42),
    (f"https://www.youtube.com/watch?v={VID}&t=1m30s", 90),
    (f"https://www.youtube.com/watch?v={VID}&t=1h2m3s", 3723),
    (f"https://www.youtube.com/embed/{VID}?start=15", 15),
    (f"https://www.youtube.com/watch?v={VID}&t=garbage", None),
])
def test_start_time(url, seconds):
    assert parse_youtube_url(url).start_seconds == seconds


@pytest.mark.parametrize("url,field,value", [
    ("https://www.youtube.com/@mkbhd", "handle", "mkbhd"),
    ("https://www.youtube.com/@mkbhd/videos", "handle", "mkbhd"),
    ("youtube.com/@Barış.Özcan", "handle", "Barış.Özcan"),
    ("https://www.youtube.com/%40encoded", "handle", "encoded"),
    (f"https://www.youtube.com/channel/{CHAN}", "channel_id", CHAN),
    (f"https://www.youtube.com/channel/{CHAN}/featured", "channel_id", CHAN),
    ("https://www.youtube.com/user/GoogleDevelopers", "username", "GoogleDevelopers"),
    ("https://www.youtube.com/c/SomeCreator", "custom_name", "SomeCreator"),
])
def test_channel_urls(url, field, value):
    r = parse_youtube_url(url)
    assert r.kind == "channel"
    assert getattr(r, field) == value


def test_channel_external_id_is_stable():
    assert parse_youtube_url("youtube.com/@abc").external_id == "@abc"
    assert parse_youtube_url(f"youtube.com/channel/{CHAN}").external_id == CHAN


@pytest.mark.parametrize("url,code", [
    ("", ErrorCode.INVALID_URL),
    ("   ", ErrorCode.INVALID_URL),
    ("https://vimeo.com/123456", ErrorCode.UNSUPPORTED_URL),
    ("https://evil.com/watch?v=dQw4w9WgXcQ", ErrorCode.UNSUPPORTED_URL),
    ("https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ", ErrorCode.UNSUPPORTED_URL),
    ("https://www.youtube.com/", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/watch", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/watch?v=short", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ_toolong", ErrorCode.INVALID_URL),
    ("https://youtu.be/", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/shorts/", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/channel/notachannel", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/@a", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/@valid/notasubpage", ErrorCode.INVALID_URL),
    ("https://www.youtube.com/playlist?list=PL123", ErrorCode.UNSUPPORTED_URL),
    ("https://www.youtube.com/results?search_query=ai", ErrorCode.UNSUPPORTED_URL),
    ("ftp://youtube.com/watch?v=dQw4w9WgXcQ", ErrorCode.INVALID_URL),
    ("javascript:alert(1)", ErrorCode.UNSUPPORTED_URL),
])
def test_invalid_urls(url, code):
    with pytest.raises(AppError) as ei:
        parse_youtube_url(url)
    assert ei.value.code == code


def test_timestamp_url():
    assert youtube_timestamp_url(VID, 125.7) == f"https://www.youtube.com/watch?v={VID}&t=125s"
