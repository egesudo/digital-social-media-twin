"""scripts/check_channel.py logic: channel link → transcripts → index → topic labels."""

import httpx

from app.diagnostics import run_channel_check
from app.errors import AppError, ErrorCode

from .conftest import raw_from_fixture
from .test_agent import CHAN, V1, V2, V3, Channel

URL = f"https://www.youtube.com/channel/{CHAN}"


def _labelled(req):
    if req.purpose == "classify":
        title = req.messages[0]["content"].split("<title>")[1].split("</title>")[0]
        return {"summary": f"About {title}.", "topics": ["Kariyer", "Yapay zekâ"]}
    raise AssertionError(req.purpose)


def test_check_runs_every_step_and_reports_labels(make_client, mock_http, fake_provider,
                                                  fake_llm):
    Channel(mock_http, [V1, V2])
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    fake_provider.set(V2, raw_from_fixture("transcript_en.json", V2))
    fake_llm.handler = _labelled
    c = make_client(youtube_api_key="TEST_KEY").container

    r = run_channel_check(c, URL, max_videos=5)

    assert r.ok and r.error is None and r.classify_skipped is None
    assert r.channel_title == "Kanal" and r.listed == 2
    assert (r.fetched, r.indexed, r.labelled) == (2, 2, 2)
    by_id = {v.youtube_id: v for v in r.videos}
    assert by_id[V1].language == "tr" and by_id[V1].segments > 0 and by_id[V1].chunks > 0
    assert by_id[V2].topics == ["Kariyer", "Yapay zekâ"]
    assert by_id[V2].summary == "About Video ZyXwVuTsRq9."
    assert r.llm_cost_usd > 0
    assert [q.purpose for q in fake_llm.requests] == ["classify", "classify"]


def test_check_reports_a_blocked_video_without_hiding_the_others(make_client, mock_http,
                                                                fake_provider, fake_llm):
    Channel(mock_http, [V1, V2, V3])
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    fake_provider.set(V2, AppError(ErrorCode.NO_TRANSCRIPT, "no captions"))
    fake_provider.set(V3, raw_from_fixture("transcript_en.json", V3))
    c = make_client(youtube_api_key="TEST_KEY").container

    r = run_channel_check(c, URL, max_videos=5)

    assert (r.listed, r.fetched, r.indexed, r.labelled) == (3, 2, 2, 2)
    failed = next(v for v in r.videos if v.youtube_id == V2)
    assert failed.status == "failed" and failed.error.startswith("NO_TRANSCRIPT")
    assert r.ok  # one caption-less video does not fail the channel


def test_check_without_claude_key_still_proves_transcripts(make_client, mock_http,
                                                           fake_provider, fake_llm):
    Channel(mock_http, [V1])
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    fake_llm.configured = False
    c = make_client(youtube_api_key="TEST_KEY").container

    r = run_channel_check(c, URL)

    # free keyword labels: every video labelled, no model call, no cost
    assert r.classify_skipped is None
    assert (r.fetched, r.labelled) == (1, 1) and r.ok
    assert fake_llm.requests == [] and r.llm_cost_usd == 0


def test_check_fails_clearly_when_every_transcript_is_blocked(make_client, mock_http,
                                                              fake_provider):
    Channel(mock_http, [V1, V2, V3])
    for vid in (V1, V2, V3):
        fake_provider.set(vid, AppError(ErrorCode.BLOCKED, "IP blocked"))
    c = make_client(youtube_api_key="TEST_KEY").container

    r = run_channel_check(c, URL)

    assert not r.ok and r.fetched == 0
    assert r.job_stopped.startswith("BLOCKED")
    # the worker stops at the first refusal instead of hammering YouTube with the rest
    assert len(fake_provider.calls) == 1
    assert [v.status for v in r.videos].count("failed") == 1
    assert [v.status for v in r.videos].count("discovered") == 2


def test_check_stops_at_the_listing_step_with_the_api_error(make_client, mock_http):
    ch = Channel(mock_http, [V1])
    ch.channels_error = httpx.Response(403, json={"error": {
        "message": "API key not valid. Please pass a valid API key.",
        "errors": [{"reason": "badRequest"}]}})
    c = make_client(youtube_api_key="BAD").container

    r = run_channel_check(c, URL)

    assert not r.ok and r.videos == []
    assert r.error.startswith("API_KEY_INVALID")


def test_check_without_youtube_key_names_the_missing_setting(make_client):
    r = run_channel_check(make_client().container, URL)
    assert r.error.startswith("API_KEY_MISSING") and not r.ok
