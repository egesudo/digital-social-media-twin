import pytest

from app.errors import AppError, ErrorCode
from app.ingestion.providers.subtitle_file import (
    SubtitleFileProvider,
    decode_bytes,
    parse_subtitles,
    parse_timestamp,
)

SRT = """1
00:00:01,000 --> 00:00:04,500
Merhaba, bugün <i>yapay zekâ</i> konuşacağız.

2
00:00:04,500 --> 00:00:08,250
İkinci satır
iki satırlık altyazı.

3
00:01:02,000 --> 00:01:05,000
Üçüncü &amp; son.
"""

VTT = """WEBVTT
Kind: captions
Language: en

NOTE this is a comment
spanning two lines

STYLE
::cue { color: yellow }

intro
00:01.000 --> 00:04.000 align:start position:0%
Hello <c>everyone</c><00:00:02.500><c> welcome</c>

00:00:04.000 --> 00:00:07.500
Second cue

1:00:00.000 --> 1:00:02.000
After one hour
"""


def test_parse_timestamp():
    assert parse_timestamp("00:00:01,000") == 1.0
    assert parse_timestamp("01:02.500") == 62.5
    assert parse_timestamp("1:00:00.000") == 3600.0


def test_parse_srt():
    segs, fmt = parse_subtitles(SRT)
    assert fmt == "srt"
    assert [s.text for s in segs] == ["Merhaba, bugün yapay zekâ konuşacağız.",
                                      "İkinci satır iki satırlık altyazı.", "Üçüncü & son."]
    assert segs[0].start == 1.0 and segs[0].duration == 3.5
    assert segs[2].start == 62.0


def test_parse_vtt_skips_header_note_style_and_strips_tags():
    segs, fmt = parse_subtitles(VTT)
    assert fmt == "vtt"
    assert [s.text for s in segs] == ["Hello everyone welcome", "Second cue", "After one hour"]
    assert segs[2].start == 3600.0


def test_windows_crlf_and_bom():
    data = ("﻿" + SRT).replace("\n", "\r\n").encode("utf-8")
    segs, _ = parse_subtitles(decode_bytes(data))
    assert len(segs) == 3 and segs[0].text.startswith("Merhaba")


def test_turkish_windows_1254_encoding():
    data = SRT.replace("â", "a").encode("cp1254")  # 'â' isn't in cp1254
    segs, _ = parse_subtitles(decode_bytes(data))
    assert segs[1].text == "İkinci satır iki satırlık altyazı."


def test_provider_builds_raw_transcript():
    raw = SubtitleFileProvider().parse(SRT.encode(), language_code="tr", filename="a.srt")
    assert raw.provider == "subtitle_file" and raw.source_type == "uploaded_subtitle"
    assert raw.video_id.startswith("file_") and raw.is_generated is False
    linked = SubtitleFileProvider().parse(SRT.encode(), language_code="tr",
                                          video_id="dQw4w9WgXcQ", filename="a.SRT")
    assert linked.video_id == "dQw4w9WgXcQ"


@pytest.mark.parametrize("content,filename", [
    (b"just some text\nwithout timings", "x.srt"),
    (b"", "x.vtt"),
    (b"WEBVTT\n\n", "x.vtt"),
    (SRT.encode(), "x.txt"),
])
def test_invalid_files(content, filename):
    with pytest.raises(AppError) as ei:
        SubtitleFileProvider().parse(content, language_code="tr", filename=filename)
    assert ei.value.code == ErrorCode.INVALID_SUBTITLE_FILE
