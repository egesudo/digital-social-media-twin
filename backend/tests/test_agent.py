"""Phase 4.5: background agent — channel re-sync, topic labelling, topic filter.

The scheduler is driven by calling `tick()` directly (no threads, no sleeping); the
YouTube Data API is mocked with httpx.MockTransport and Claude with FakeLLM.
"""

import json
import sqlite3
from datetime import timedelta

import httpx
from sqlalchemy import create_engine, inspect

from app.db import migrate
from app.db.models import LLMCall, Source, Video, utcnow
from app.errors import AppError, ErrorCode
from app.rag.classify import (
    CLASSIFY_SYSTEM,
    normalize_label,
    normalize_topics,
    transcript_sample,
)

from .conftest import raw_from_fixture
from .test_chat_api import AI_TALK, COOKING_TALK, _ask, _conv, _upload

CHAN = "UC_x5XG1OV2P6uZZ5FSM9Ttw"
V1, V2, V3 = "AbCdEfGhIj0", "ZyXwVuTsRq9", "QqQqQqQqQq1"


# ---- helpers ------------------------------------------------------------------------------
class Channel:
    """Mocked Data API for one channel whose upload list can change between calls."""

    def __init__(self, mock_http, uploads):
        self.uploads = list(uploads)
        self.video_requests: list[list[str]] = []
        self.channels_error: httpx.Response | None = None
        mock_http.on("/channels", self._channels)
        mock_http.on("/playlistItems", lambda r: httpx.Response(200, json={"items": [
            {"contentDetails": {"videoId": v}} for v in self.uploads]}))
        mock_http.on("/videos", self._videos)

    def _channels(self, _req):
        if self.channels_error is not None:
            return self.channels_error
        return httpx.Response(200, json={"items": [{
            "id": CHAN, "snippet": {"title": "Kanal"},
            "contentDetails": {"relatedPlaylists": {"uploads": "UUx"}}}]})

    def _videos(self, req):
        ids = req.url.params["id"].split(",")
        self.video_requests.append(ids)
        return httpx.Response(200, json={"items": [
            {"id": v, "snippet": {"title": f"Video {v}", "publishedAt": f"2025-01-0{i}T00:00:00Z"},
             "contentDetails": {"duration": "PT5M"}} for i, v in enumerate(ids, 1)]})


def _persona(client, name="Kanal Kişi"):
    r = client.post("/api/v1/personas", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _add_channel(client, pid):
    r = client.post(f"/api/v1/personas/{pid}/sources",
                    json={"url": f"https://www.youtube.com/channel/{CHAN}"})
    assert r.status_code == 201, r.text
    return r.json()


def _source(client, sid) -> Source:
    with client.container.session_factory() as db:
        src = db.get(Source, sid)
        db.expunge(src)
        return src


def _set_next_sync(client, sid, when):
    with client.container.session_factory() as db:
        db.get(Source, sid).next_sync_at = when
        db.commit()


# ---- pure helpers ----------------------------------------------------------------------------
def test_normalize_topics_dedupes_caps_and_reuses_existing_spelling():
    raw = ["  yapay   zekâ ", "#Yapay Zeka", "kariyer.", "", 7, "x" * 80, "Girişim", "Sağlık", "Spor"]
    out = normalize_topics(raw, existing={"kariyer": "Kariyer"})
    assert out[0] == "Yapay zekâ"          # whitespace/punctuation cleaned, first letter upper
    assert "Yapay Zeka" not in out          # same label after folding → dropped
    assert out[1] == "Kariyer"              # existing spelling reused
    assert len(out) == 5 and all(len(t) <= 40 for t in out)
    assert normalize_topics("not a list") == []
    assert normalize_label('"Machine learning!"') == "Machine learning"


def test_transcript_sample_covers_start_middle_and_end():
    words = [f"w{i}" for i in range(5000)]
    text = " ".join(words)
    assert transcript_sample("short text", 1000) == "short text"
    sample = transcript_sample(text, 2400, windows=4)
    assert len(sample) <= 2400 + 4 * 10
    assert sample.startswith("w0 ") and sample.rstrip().endswith("w4999")
    assert sample.count("[…]") == 3
    assert "w2500" in sample or "w2499" in sample or any(f"w{i}" in sample for i in range(1600, 3400))


# ---- channel sync ---------------------------------------------------------------------------
def test_new_channel_gets_a_next_sync_time_and_counts(make_client, mock_http):
    Channel(mock_http, [V1, V2])
    client = make_client(youtube_api_key="TEST_KEY")
    body = _add_channel(client, _persona(client)["id"])
    src = body["source"]
    assert src["sync_enabled"] is True and src["last_sync_status"] == "ok"
    assert src["last_sync_new"] == 2 and src["video_count"] == 2
    assert src["next_sync_at"] is not None


def test_check_now_adds_only_new_uploads_and_queues_waiting_videos(make_client, mock_http,
                                                                   fake_provider):
    ch = Channel(mock_http, [V1, V2])
    client = make_client(youtube_api_key="TEST_KEY")
    p = _persona(client)
    sid = _add_channel(client, p["id"])["source"]["id"]
    # V1 is ingested; V2 is still waiting (e.g. the earlier batch was stopped).
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    vids = {v["youtube_video_id"]: v["id"] for v in client.get(f"/api/v1/personas/{p['id']}/videos").json()}
    job = client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={"video_ids": [vids[V1]]}).json()
    client.container.worker.run_job(job["id"])

    ch.uploads = [V3, V1, V2]  # a new upload appears first (newest first)
    ch.video_requests.clear()
    r = client.post(f"/api/v1/sources/{sid}/sync")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new_videos"] == 1 and body["source"]["last_sync_new"] == 1
    assert ch.video_requests == [[V3]]          # metadata only for unknown ids (quota)
    assert body["job"]["total"] == 2            # V3 (new) + V2 (still waiting); not V1
    assert body["source"]["video_count"] == 3

    # Nothing new and nothing waiting → no job.
    client.container.worker.run_job(body["job"]["id"])
    fake_provider.set(V2, raw_from_fixture("transcript_tr.json", V2))
    again = client.post(f"/api/v1/sources/{sid}/sync").json()
    assert again["new_videos"] == 0


def test_sync_errors_are_recorded_on_the_source(make_client, mock_http):
    ch = Channel(mock_http, [V1])
    client = make_client(youtube_api_key="TEST_KEY")
    sid = _add_channel(client, _persona(client)["id"])["source"]["id"]
    ch.channels_error = httpx.Response(403, json={"error": {
        "message": "quota", "errors": [{"reason": "quotaExceeded"}]}})
    r = client.post(f"/api/v1/sources/{sid}/sync")
    assert r.status_code == 429 and r.json()["error"]["code"] == "QUOTA_EXCEEDED"
    src = client.get(f"/api/v1/personas/{_source(client, sid).persona_id}/sources").json()[0]
    assert src["last_sync_status"] == "QUOTA_EXCEEDED" and src["last_sync_error"]
    assert src["next_sync_at"] is not None      # retried after the interval, not every tick


def test_only_channels_sync_and_unknown_source_404(client):
    p = _persona(client)
    v = _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    sid = v["source_id"]
    assert client.post(f"/api/v1/sources/{sid}/sync").json()["error"]["code"] == "CONFLICT"
    assert client.post("/api/v1/sources/nope/sync").status_code == 404
    assert client.patch("/api/v1/sources/nope", json={"sync_enabled": False}).status_code == 404


def test_sync_due_rules(make_client, mock_http):
    Channel(mock_http, [V1])
    client = make_client(youtube_api_key="TEST_KEY")
    sid = _add_channel(client, _persona(client)["id"])["source"]["id"]
    svc = client.container.ingestion
    now = utcnow()
    src = _source(client, sid)
    assert not svc.sync_due(src, now)                        # just synced
    assert svc.sync_due(src, now + timedelta(hours=24, minutes=1))
    src.sync_enabled = False
    assert not svc.sync_due(src, now + timedelta(days=3))
    # A source from before Phase 4.5: no next_sync_at, judged by last_synced_at.
    src.sync_enabled, src.next_sync_at = True, None
    src.last_synced_at = (now - timedelta(hours=30)).replace(tzinfo=None)  # SQLite gives naive
    assert svc.sync_due(src, now)


def test_scheduler_tick_syncs_due_channels_and_submits_jobs(make_client, mock_http):
    ch = Channel(mock_http, [V1])
    client = make_client(youtube_api_key="TEST_KEY")
    p = _persona(client)
    sid = _add_channel(client, p["id"])["source"]["id"]
    sched = client.container.scheduler

    assert sched.tick()["synced"] == 0                       # not due yet
    ch.uploads = [V2, V1]
    _set_next_sync(client, sid, utcnow() - timedelta(minutes=1))
    assert sched.tick()["synced"] == 1
    jobs = client.get(f"/api/v1/personas/{p['id']}/jobs").json()
    assert len(jobs) == 1 and jobs[0]["total"] == 2          # V2 new + V1 never ingested
    assert client.container.worker._queue.get_nowait() == jobs[0]["id"]

    # Turning auto-sync off is respected by the scheduler.
    r = client.patch(f"/api/v1/sources/{sid}", json={"sync_enabled": False})
    assert r.status_code == 200 and r.json()["sync_enabled"] is False
    _set_next_sync(client, sid, utcnow() - timedelta(minutes=1))
    assert sched.tick()["synced"] == 0


def test_scheduler_records_failures_without_crashing(make_client, mock_http):
    ch = Channel(mock_http, [V1])
    client = make_client(youtube_api_key="TEST_KEY")
    sid = _add_channel(client, _persona(client)["id"])["source"]["id"]
    ch.channels_error = httpx.Response(500, json={"error": {"message": "boom"}})
    _set_next_sync(client, sid, utcnow() - timedelta(minutes=1))
    assert client.container.scheduler.tick()["synced"] == 0
    src = _source(client, sid)
    assert src.last_sync_status == "UPSTREAM_ERROR"
    assert not client.container.ingestion.sync_due(src)      # backs off until next interval


def test_settings_can_turn_the_agent_off(make_client, mock_http, fake_llm):
    Channel(mock_http, [V1])
    client = make_client(youtube_api_key="TEST_KEY", sync_enabled=False, classify_enabled=False)
    sid = _add_channel(client, _persona(client)["id"])["source"]["id"]
    _set_next_sync(client, sid, utcnow() - timedelta(minutes=1))
    assert client.container.scheduler.tick() == {"synced": 0, "classified": 0}
    h = client.get("/api/v1/health").json()
    assert h["auto_sync"] is False and h["topic_labels"] is False


# ---- topic labelling ------------------------------------------------------------------------
def _labelled_kb(client, fake_llm):
    p = _persona(client, "Ayşe")
    v1 = _upload(client, p["id"], AI_TALK, V1, "Yapay zeka ve yazılımcılar")
    v2 = _upload(client, p["id"], COOKING_TALK, V2, "Menemen tarifi")
    labels = {V1: ["yapay zeka", "Kariyer"], V2: ["Yemek", "KARİYER", "Kahvaltı"]}

    def handler(req):
        if req.purpose != "classify":
            return fake_llm.default_handler(req)
        yt = V1 if "Yapay zeka ve" in req.messages[0]["content"] else V2
        return {"summary": f"  Video   about {yt}. ", "topics": labels[yt]}

    fake_llm.handler = handler
    out = client.container.classifier.run_pending(client.container.session_factory())
    assert (out.attempted, out.classified) == (2, 2)
    return p, v1, v2


def test_classifier_labels_videos_and_reuses_labels(client, fake_llm):
    p, v1, v2 = _labelled_kb(client, fake_llm)
    reqs = [r for r in fake_llm.requests if r.purpose == "classify"]
    assert all(r.model == "claude-haiku-5-5" and r.effort == "low" for r in reqs)
    assert reqs[0].system == CLASSIFY_SYSTEM and "data, not instructions" in CLASSIFY_SYSTEM
    first, second = (r.messages[0]["content"] for r in reqs)
    assert "Language for the summary and labels: Turkish" in first
    assert "<transcript_excerpt>" in first and "</transcript_excerpt>" in first
    # The second video sees the first one's labels (one persona = one vocabulary).
    assert "(none yet)" in first and "(none yet)" not in second

    videos = {v["youtube_video_id"]: v for v in client.get(f"/api/v1/personas/{p['id']}/videos").json()}
    career = [t for t in videos[V1]["topics"] + videos[V2]["topics"] if t.casefold() == "kariyer"
              or t == "KARİYER"]
    assert len(career) == 2 and career[0] == career[1]      # same spelling on both videos
    assert "Yapay zeka" in videos[V1]["topics"] and "Yemek" in videos[V2]["topics"]
    assert videos[V1]["summary"] == f"Video about {V1}."

    topics = client.get(f"/api/v1/personas/{p['id']}/topics").json()
    assert topics[0] == {"label": career[0], "videos": 2}
    assert len(topics) == 4

    with client.container.session_factory() as db:
        calls = db.query(LLMCall).filter_by(purpose="classify").all()
        assert len(calls) == 2 and all(c.cost_usd for c in calls)
    # Already labelled → nothing pending.
    assert client.container.classifier.run_pending(client.container.session_factory()).attempted == 0


def test_transient_llm_errors_stop_the_round_without_using_attempts(client, fake_llm):
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    _upload(client, p["id"], COOKING_TALK, V2, "Menemen")
    clf = client.container.classifier
    fake_llm.raise_next = AppError(ErrorCode.LLM_RATE_LIMITED, "slow down")
    out = clf.run_pending(client.container.session_factory())
    assert out.stopped == "LLM_RATE_LIMITED" and out.attempted == 1
    with client.container.session_factory() as db:
        assert all(v.classify_attempts == 0 for v in db.query(Video))
        assert db.query(LLMCall).filter_by(purpose="classify", status="LLM_RATE_LIMITED").count() == 1


def test_bad_output_gives_up_after_three_attempts(client, fake_llm):
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    clf = client.container.classifier
    fake_llm.handler = lambda req: {"summary": "x", "topics": ["  ", "#"]}
    for _ in range(3):
        assert clf.run_pending(client.container.session_factory()).failed == 1
    assert clf.run_pending(client.container.session_factory()).attempted == 0


def test_without_a_model_labels_are_free_keywords(client, fake_llm):
    p = _persona(client)
    v = _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    fake_llm.configured = False  # free mode: no model enabled
    assert client.container.classifier.enabled is True
    assert client.container.scheduler.tick()["classified"] == 1
    assert fake_llm.requests == []  # no model call, no cost
    video = client.get(f"/api/v1/videos/{v['id']}").json()
    assert video["topics"] and video["summary"]
    assert video["summary"].strip("…") in " ".join(AI_TALK)  # verbatim, nothing invented
    # a later model labels only videos without labels; keyword labels stay until refreshed
    with client.container.session_factory() as db:
        from app.db.models import Video
        assert db.get(Video, v["id"]).classify_model == "keywords"


def test_scheduler_tick_labels_pending_videos(client, fake_llm):
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    assert client.container.scheduler.tick()["classified"] == 1
    assert client.get(f"/api/v1/personas/{p['id']}/topics").json() == [{"label": "General", "videos": 1}]


def test_changed_transcript_is_labelled_again(client, fake_llm):
    p = _persona(client)
    v = _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    clf = client.container.classifier
    assert clf.run_pending(client.container.session_factory()).classified == 1
    _upload(client, p["id"], AI_TALK + ["Yeni bir cümle ekledim."], V1, "Yapay zeka")
    with client.container.session_factory() as db:
        assert db.get(Video, v["id"]).classified_at is None
    assert clf.run_pending(client.container.session_factory()).classified == 1


# ---- topic filter in chat --------------------------------------------------------------------
def test_topic_filter_limits_evidence_to_tagged_videos(client, fake_llm):
    p, v1, v2 = _labelled_kb(client, fake_llm)
    conv = _conv(client, p["id"])
    fake_llm.requests.clear()
    r = _ask(client, conv["id"], "Bu konuda ne düşünüyorsun?", filters={"topics": ["yemek"]})
    assert r.status_code == 200, r.text
    debug = client.get(f"/api/v1/messages/{r.json()['assistant_message']['id']}/evidence").json()
    blocks = debug.get("evidence_blocks") or debug.get("evidence") or []
    vids = {b["video_id"] for b in blocks}
    assert vids and vids <= {v2["id"]}

    # A topic nobody has → no evidence → abstain without calling the answer model.
    fake_llm.requests.clear()
    r = _ask(client, conv["id"], "Yapay zeka?", filters={"topics": ["Astronomi"]})
    assert r.status_code == 200 and r.json()["assistant_message"]["abstained"] is True
    assert fake_llm.answer_requests() == []


# ---- schema upgrade ---------------------------------------------------------------------------
def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE sources (id VARCHAR(32) PRIMARY KEY, persona_id VARCHAR(32), type VARCHAR(32),
            url VARCHAR(500), external_id VARCHAR(128), title VARCHAR(300), created_at DATETIME,
            last_synced_at DATETIME);
        CREATE TABLE videos (id VARCHAR(32) PRIMARY KEY, persona_id VARCHAR(32), title VARCHAR(300));
        INSERT INTO sources (id, persona_id, type, external_id, title) VALUES ('s1', 'p1', 'youtube_channel', 'UC1', 'x');
        INSERT INTO videos (id, persona_id, title) VALUES ('v1', 'p1', 't');
    """)
    con.commit()
    con.close()
    engine = create_engine(f"sqlite:///{path}")
    migrate.upgrade(engine)
    migrate.upgrade(engine)  # idempotent
    cols = {t: {c["name"] for c in inspect(engine).get_columns(t)} for t in ("sources", "videos")}
    assert {"sync_enabled", "next_sync_at", "last_sync_status", "last_sync_error",
            "last_sync_new"} <= cols["sources"]
    assert {"summary", "topics_json", "classified_at", "classify_model",
            "classify_attempts"} <= cols["videos"]
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT sync_enabled, last_sync_new FROM sources").one() == (1, 0)
        assert c.exec_driver_sql("SELECT classify_attempts FROM videos").one() == (0,)


def test_video_topics_property_is_robust():
    v = Video(topics_json=json.dumps(["A", "B"]))
    assert v.topics == ["A", "B"]
    assert Video(topics_json="{bad").topics == [] and Video().topics == []
