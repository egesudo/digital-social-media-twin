"""End-to-end through the HTTP API + worker (worker run synchronously, no threads)."""

import httpx

from app.errors import AppError, ErrorCode

from .conftest import raw_from_fixture

V1, V2, V3 = "AbCdEfGhIj0", "ZyXwVuTsRq9", "QqQqQqQqQq1"
CHAN = "UC_x5XG1OV2P6uZZ5FSM9Ttw"


def _persona(client, name="Test Kişi", **kw):
    r = client.post("/api/v1/personas", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _add(client, pid, url, **kw):
    return client.post(f"/api/v1/personas/{pid}/sources", json={"url": url, **kw})


def _run_job(client, job_id):
    client.container.worker.run_job(job_id)
    return client.get(f"/api/v1/jobs/{job_id}").json()


# ---- system & personas ----------------------------------------------------------------
def test_health(client):
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert body["youtube_api_key_configured"] is False
    assert body["transcript_languages"] == ["tr", "en"]


def test_persona_crud(client):
    p = _persona(client, description="AI girişimcisi", languages=["tr", "en"])
    assert p["languages"] == ["tr", "en"] and p["stats"]["videos_total"] == 0

    r = client.patch(f"/api/v1/personas/{p['id']}", json={"name": "Yeni Ad", "languages": ["en"]})
    assert r.json()["name"] == "Yeni Ad" and r.json()["languages"] == ["en"]
    assert [x["id"] for x in client.get("/api/v1/personas").json()] == [p["id"]]

    assert client.delete(f"/api/v1/personas/{p['id']}").status_code == 204
    r = client.get(f"/api/v1/personas/{p['id']}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_persona_validation_uses_error_envelope(client):
    for body in ({"name": "   "}, {"name": "x", "languages": ["turkish"]}, {"name": "x", "languages": []}):
        r = client.post("/api/v1/personas", json=body)
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "VALIDATION_ERROR"


# ---- full ingestion flow ----------------------------------------------------------------
def test_video_url_to_unified_transcript(client, fake_provider):
    p = _persona(client)
    r = _add(client, p["id"], f"https://youtu.be/{V1}?t=30")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "video" and len(body["added"]) == 1
    video = body["added"][0]
    assert video["status"] == "discovered" and video["title"] == "oEmbed title"

    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    job = client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()
    assert job["status"] == "queued" and job["total"] == 1
    job = _run_job(client, job["id"])
    assert job["status"] == "completed" and job["succeeded"] == 1 and job["failed"] == 0

    t = client.get(f"/api/v1/videos/{video['id']}/transcript").json()
    assert t["persona_id"] == p["id"] and t["language"] == "tr"
    assert t["source_type"] == "youtube_caption" and t["permission_status"] == "unverified"
    assert t["processing_status"] == "completed" and t["is_generated"] is True
    assert t["segments"][0] == {"text": "merhaba arkadaşlar bugün yapay zeka ve yazılım",
                                "start": 3.2, "end": 7.4}
    assert client.get(f"/api/v1/videos/{video['id']}").json()["status"] == "processed"

    stats = client.get(f"/api/v1/personas/{p['id']}").json()["stats"]
    assert stats["by_status"] == {"processed": 1} and stats["segments_total"] == len(t["segments"])


def test_duplicate_video_is_detected(client):
    p = _persona(client)
    _add(client, p["id"], f"https://www.youtube.com/watch?v={V1}")
    r = _add(client, p["id"], f"https://youtu.be/{V1}").json()
    assert r["added"] == [] and len(r["already_present"]) == 1
    assert len(client.get(f"/api/v1/personas/{p['id']}/videos").json()) == 1


def test_same_video_in_two_personas_is_independent(client, fake_provider):
    a, b = _persona(client, "A"), _persona(client, "B")
    va = _add(client, a["id"], V1).json()["added"][0]
    vb = _add(client, b["id"], V1).json()["added"][0]
    assert va["id"] != vb["id"]

    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    job = client.post(f"/api/v1/personas/{a['id']}/videos/ingest", json={}).json()
    _run_job(client, job["id"])
    assert client.get(f"/api/v1/videos/{va['id']}").json()["status"] == "processed"
    assert client.get(f"/api/v1/videos/{vb['id']}").json()["status"] == "discovered"


def test_ingest_ignores_video_ids_from_other_personas(client):
    a, b = _persona(client, "A"), _persona(client, "B")
    vb = _add(client, b["id"], V1).json()["added"][0]
    r = client.post(f"/api/v1/personas/{a['id']}/videos/ingest", json={"video_ids": [vb["id"]]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICT"


def test_failed_video_records_error_and_can_be_retried(client, fake_provider):
    p = _persona(client)
    v = _add(client, p["id"], V1).json()["added"][0]
    fake_provider.set(V1, AppError(ErrorCode.NO_TRANSCRIPT, "none"))
    job = _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    assert job["failed"] == 1 and job["status"] == "completed"
    video = client.get(f"/api/v1/videos/{v['id']}").json()
    assert video["status"] == "failed" and video["error_code"] == "NO_TRANSCRIPT"

    fake_provider.set(V1, raw_from_fixture("transcript_en.json", V1))
    job = _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    assert job["succeeded"] == 1
    assert client.get(f"/api/v1/videos/{v['id']}").json()["error_code"] is None


def test_network_errors_are_retried(client, fake_provider):
    p = _persona(client)
    _add(client, p["id"], V1)
    fake_provider.set(V1, AppError(ErrorCode.NETWORK, "flaky"), AppError(ErrorCode.NETWORK, "flaky"),
                      raw_from_fixture("transcript_en.json", V1))
    job = _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    assert job["succeeded"] == 1 and fake_provider.calls == [V1, V1, V1]


def test_blocked_stops_batch_and_requeues_rest(client, fake_provider):
    p = _persona(client)
    for v in (V1, V2, V3):
        _add(client, p["id"], v)
    fake_provider.set(V1, AppError(ErrorCode.BLOCKED, "IpBlocked"))
    fake_provider.set(V2, AppError(ErrorCode.BLOCKED, "IpBlocked"))
    fake_provider.set(V3, AppError(ErrorCode.BLOCKED, "IpBlocked"))
    job = _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    assert job["status"] == "stopped" and "BLOCKED" in job["error"]
    assert len(fake_provider.calls) == 1  # did not keep hammering YouTube
    statuses = sorted(v["status"] for v in client.get(f"/api/v1/personas/{p['id']}/videos").json())
    assert statuses == ["discovered", "discovered", "failed"]


def test_identical_refetch_is_a_noop_and_changed_refetch_replaces(client, fake_provider):
    p = _persona(client)
    v = _add(client, p["id"], V1).json()["added"][0]
    raw = raw_from_fixture("transcript_en.json", V1)
    fake_provider.set(V1, raw)
    _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    first = client.get(f"/api/v1/videos/{v['id']}/transcript").json()

    _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest",
                                 json={"video_ids": [v["id"]]}).json()["id"])
    again = client.get(f"/api/v1/videos/{v['id']}/transcript").json()
    assert again["segments"] == first["segments"] and len(again["available_transcripts"]) == 1

    raw2 = raw_from_fixture("transcript_en.json", V1)
    raw2.segments = raw2.segments[:2]
    fake_provider.set(V1, raw2)
    _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest",
                                 json={"video_ids": [v["id"]]}).json()["id"])
    changed = client.get(f"/api/v1/videos/{v['id']}/transcript").json()
    assert len(changed["segments"]) == 2 and len(changed["available_transcripts"]) == 1


def test_reprocess_and_delete(client, fake_provider):
    p = _persona(client)
    v = _add(client, p["id"], V1).json()["added"][0]
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    before = client.get(f"/api/v1/videos/{v['id']}/transcript").json()["segments"]
    assert client.post(f"/api/v1/videos/{v['id']}/reprocess").json()["status"] == "processed"
    assert client.get(f"/api/v1/videos/{v['id']}/transcript").json()["segments"] == before

    assert client.delete(f"/api/v1/videos/{v['id']}").status_code == 204
    assert client.get(f"/api/v1/videos/{v['id']}").status_code == 404
    assert client.get(f"/api/v1/personas/{p['id']}").json()["stats"]["segments_total"] == 0


# ---- URL errors / channels ------------------------------------------------------------
def test_invalid_url_error_envelope(client):
    p = _persona(client)
    r = _add(client, p["id"], "https://vimeo.com/123")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "UNSUPPORTED_URL"


def test_channel_without_api_key(client):
    p = _persona(client)
    r = _add(client, p["id"], "https://www.youtube.com/@somecreator")
    assert r.status_code == 400 and r.json()["error"]["code"] == "API_KEY_MISSING"


def test_channel_with_api_key(make_client, mock_http):
    mock_http.on("/channels", lambda r: httpx.Response(200, json={"items": [{
        "id": CHAN, "snippet": {"title": "Kanal"},
        "contentDetails": {"relatedPlaylists": {"uploads": "UUx"}}}]}))
    mock_http.on("/playlistItems", lambda r: httpx.Response(200, json={"items": [
        {"contentDetails": {"videoId": V1}}, {"contentDetails": {"videoId": V2}}]}))
    mock_http.on("/videos", lambda r: httpx.Response(200, json={"items": [
        {"id": vid, "snippet": {"title": f"Video {vid}", "publishedAt": "2025-01-0{i}T00:00:00Z"},
         "contentDetails": {"duration": "PT5M"}} for i, vid in enumerate(r.url.params["id"].split(","), 1)]}))
    client = make_client(youtube_api_key="TEST_KEY")
    assert client.get("/api/v1/health").json()["youtube_api_key_configured"] is True

    p = _persona(client)
    body = _add(client, p["id"], "https://www.youtube.com/@kanal/videos", max_videos=10).json()
    assert body["kind"] == "channel" and body["source"]["external_id"] == CHAN
    assert [v["youtube_video_id"] for v in body["added"]] == [V1, V2]
    assert body["added"][0]["duration_s"] == 300

    again = _add(client, p["id"], f"https://www.youtube.com/channel/{CHAN}").json()
    assert again["added"] == [] and len(again["already_present"]) == 2
    assert len(client.get(f"/api/v1/personas/{p['id']}/sources").json()) == 1


# ---- subtitle upload ---------------------------------------------------------------------
SRT = "1\r\n00:00:01,000 --> 00:00:03,000\r\nMerhaba dünya\r\n\r\n2\r\n00:00:03,000 --> 00:00:05,000\r\nİkinci satır\r\n"


def test_subtitle_upload_linked_to_youtube(client):
    p = _persona(client)
    r = client.post(f"/api/v1/personas/{p['id']}/sources/subtitle",
                    files={"file": ("konusma.srt", SRT.encode("cp1254"), "application/x-subrip")},
                    data={"language": "tr", "title": "Konuşma", "rights_confirmed": "true",
                          "youtube_url": f"https://youtu.be/{V1}"})
    assert r.status_code == 201, r.text
    v = r.json()
    assert v["status"] == "processed" and v["youtube_video_id"] == V1
    t = client.get(f"/api/v1/videos/{v['id']}/transcript").json()
    assert t["provider"] == "subtitle_file" and t["permission_status"] == "user_attested"
    assert [s["text"] for s in t["segments"]] == ["Merhaba dünya", "İkinci satır"]


def test_upload_prefers_uploaded_transcript_over_youtube_caption(client, fake_provider):
    p = _persona(client)
    v = _add(client, p["id"], V1).json()["added"][0]
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    r = client.post(f"/api/v1/personas/{p['id']}/sources/subtitle",
                    files={"file": ("a.srt", SRT.encode(), "text/plain")},
                    data={"language": "tr", "youtube_url": V1})
    assert r.json()["id"] == v["id"]  # attached to the existing video, not a duplicate
    t = client.get(f"/api/v1/videos/{v['id']}/transcript").json()
    assert t["provider"] == "subtitle_file" and len(t["available_transcripts"]) == 2


def test_upload_rejects_bad_files(make_client):
    client = make_client(max_upload_mb=1)
    p = _persona(client)
    url = f"/api/v1/personas/{p['id']}/sources/subtitle"
    r = client.post(url, files={"file": ("a.txt", b"hello", "text/plain")}, data={"language": "tr"})
    assert r.json()["error"]["code"] == "INVALID_SUBTITLE_FILE"
    r = client.post(url, files={"file": ("a.srt", b"x" * (1024 * 1024 + 1), "text/plain")},
                    data={"language": "tr"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "FILE_TOO_LARGE"
    r = client.post(url, files={"file": ("a.srt", SRT.encode(), "text/plain")},
                    data={"language": "turkish"})
    assert r.status_code == 422


# ---- worker recovery ---------------------------------------------------------------------
def test_worker_recovers_interrupted_jobs(client, fake_provider):
    p = _persona(client)
    _add(client, p["id"], V1)
    job = client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()
    assert client.container.worker.recover() == [job["id"]]
    fake_provider.set(V1, raw_from_fixture("transcript_en.json", V1))
    assert _run_job(client, job["id"])["status"] == "completed"


def test_deleting_persona_cascades_everything(client, fake_provider):
    p = _persona(client)
    v = _add(client, p["id"], V1).json()["added"][0]
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    job = _run_job(client, client.post(f"/api/v1/personas/{p['id']}/videos/ingest", json={}).json()["id"])
    assert client.delete(f"/api/v1/personas/{p['id']}").status_code == 204
    assert client.get(f"/api/v1/videos/{v['id']}").status_code == 404
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    from sqlalchemy import func, select

    from app.db.models import Segment, Source, Transcript
    with client.container.session_factory() as db:
        for model in (Segment, Transcript, Source):
            assert db.scalar(select(func.count()).select_from(model)) == 0
