"""YouTubeTranscriptApiProvider: track selection, unified output, error mapping.

Fakes return the library's *real* FetchedTranscript dataclasses and raise its *real*
exception classes, so a breaking change in the library surfaces here.
"""

import pytest
import requests
from youtube_transcript_api import (
    AgeRestricted,
    InvalidVideoId,
    IpBlocked,
    PoTokenRequired,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
    VideoUnplayable,
    YouTubeDataUnparsable,
    YouTubeRequestFailed,
)

from app.errors import AppError, ErrorCode
from app.ingestion.providers.youtube_transcript import YouTubeTranscriptApiProvider, choose_track

from .conftest import FakeTrack, FakeYTApi, track_from_fixture

V = "AbCdEfGhIj0"


def provider_for(api: FakeYTApi) -> YouTubeTranscriptApiProvider:
    return YouTubeTranscriptApiProvider(api_factory=lambda: api)


def t(code, generated, name=None):
    return FakeTrack(V, code, name or code, generated)


# ---- selection ----------------------------------------------------------------------
def test_prefers_manual_over_generated_in_any_wanted_language():
    tracks = [t("tr", True), t("en", False)]
    assert choose_track(tracks, ["tr", "en"]).language_code == "en"


def test_respects_language_priority_within_same_kind():
    tracks = [t("en", False), t("tr", False)]
    assert choose_track(tracks, ["tr", "en"]).language_code == "tr"


def test_falls_back_to_generated():
    assert choose_track([t("de", False), t("tr", True)], ["tr", "en"]).language_code == "tr"


def test_regional_variants_match_base_language():
    assert choose_track([t("en-GB", False)], ["en"]).language_code == "en-GB"
    assert choose_track([t("en-GB", False), t("en", False)], ["en"]).language_code == "en"
    assert choose_track([t("en", False)], ["en-US"]) is None


def test_no_match_returns_none():
    assert choose_track([t("de", False), t("fr", True)], ["tr", "en"]) is None


# ---- fetch → unified RawTranscript ----------------------------------------------------
def test_fetch_returns_unified_raw_transcript():
    api = FakeYTApi([track_from_fixture("transcript_tr.json")])
    raw = provider_for(api).fetch(V, ["tr", "en"])
    assert raw.provider == "youtube_transcript_api"
    assert raw.source_type == "youtube_caption"
    assert raw.language_code == "tr" and raw.is_generated is True
    assert raw.segments[1].text == "merhaba arkadaşlar bugün yapay zeka"
    assert raw.segments[1].start == 3.2 and raw.segments[1].duration == 4.1
    assert [tr.language_code for tr in raw.available_tracks] == ["tr"]
    assert api.calls == [V]


def test_fetch_no_wanted_language_lists_available():
    api = FakeYTApi([t("de", False), t("fr", True)])
    with pytest.raises(AppError) as ei:
        provider_for(api).fetch(V, ["tr", "en"])
    assert ei.value.code == ErrorCode.NO_TRANSCRIPT
    assert "de" in ei.value.message and "fr(auto)" in ei.value.message


def test_new_api_instance_per_fetch():
    made = []

    def factory():
        made.append(1)
        return FakeYTApi([t("en", False)])

    p = YouTubeTranscriptApiProvider(api_factory=factory)
    p.fetch(V, ["en"])
    p.fetch(V, ["en"])
    assert len(made) == 2  # library instances are not thread-safe → never shared


# ---- error mapping (real library exception classes) -------------------------------------
class _Resp:
    status_code = 500


@pytest.mark.parametrize("exc,code", [
    (TranscriptsDisabled(V), ErrorCode.NO_TRANSCRIPT),
    (VideoUnavailable(V), ErrorCode.VIDEO_UNAVAILABLE),
    (InvalidVideoId(V), ErrorCode.VIDEO_UNAVAILABLE),
    (VideoUnplayable(V, "Private video", []), ErrorCode.VIDEO_UNAVAILABLE),
    (AgeRestricted(V), ErrorCode.AGE_RESTRICTED),
    (RequestBlocked(V), ErrorCode.BLOCKED),
    (IpBlocked(V), ErrorCode.BLOCKED),
    (PoTokenRequired(V), ErrorCode.BLOCKED),
    (YouTubeDataUnparsable(V), ErrorCode.PARSE_ERROR),
    (YouTubeRequestFailed(V, requests.HTTPError("500 Server Error")), ErrorCode.NETWORK),
    # Seen live in the dev container: proxy failures are NOT library exceptions.
    (requests.exceptions.ProxyError("Unable to connect to proxy"), ErrorCode.NETWORK),
    (requests.exceptions.ConnectionError("DNS failure"), ErrorCode.NETWORK),
    (requests.exceptions.Timeout("read timeout"), ErrorCode.NETWORK),
    (ValueError("something odd"), ErrorCode.INTERNAL),
])
def test_list_errors_are_mapped(exc, code):
    with pytest.raises(AppError) as ei:
        provider_for(FakeYTApi(list_exc=exc)).fetch(V, ["tr"])
    assert ei.value.code == code
    assert len(ei.value.message) <= 500
    assert ei.value.retryable == (code == ErrorCode.NETWORK)


def test_errors_during_track_fetch_are_mapped_too():
    api = FakeYTApi([FakeTrack(V, "tr", "Turkish", False, exc=IpBlocked(V))])
    with pytest.raises(AppError) as ei:
        provider_for(api).fetch(V, ["tr"])
    assert ei.value.code == ErrorCode.BLOCKED
