"""Phase 6 setup screen: .env editing, the local-only guard, key hot-swap, connection tests."""

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.env_file import update_env_file
from app.errors import AppError, ErrorCode
from app.llm.claude import ClaudeClient
from app.setup_service import key_hint, validate_key

from .conftest import raw_from_fixture
from .test_agent import CHAN, V1, Channel

ANT = "sk-ant-api03-" + "A" * 40 + "wxyz"
YT = "AIza" + "B" * 35


# ---- .env editing ------------------------------------------------------------------------
def test_update_env_file_keeps_other_lines_and_line_endings(tmp_path):
    p = tmp_path / ".env"
    p.write_bytes(b"# my settings\r\nLOG_LEVEL=DEBUG\r\nexport youtube_api_key=old\r\n\r\n"
                  b"ANTHROPIC_API_KEY=old-claude\r\n")
    update_env_file(p, {"YOUTUBE_API_KEY": "new", "ANTHROPIC_API_KEY": None,
                        "SYNC_ENABLED": "false"})
    assert p.read_bytes() == (b"# my settings\r\nLOG_LEVEL=DEBUG\r\nYOUTUBE_API_KEY=new\r\n\r\n"
                              b"SYNC_ENABLED=false\r\n")


def test_update_env_file_creates_quotes_and_drops_duplicates(tmp_path):
    p = tmp_path / "sub" / ".env"
    p.parent.mkdir()
    update_env_file(p, {"A_KEY": 'va lue"x'})
    assert p.read_text() == 'A_KEY="va lue\\"x"\n'
    p.write_text("A_KEY=1\nA_KEY=2\n")
    update_env_file(p, {"A_KEY": "3"})
    assert p.read_text() == "A_KEY=3\n"


def test_key_validation_and_hint():
    assert validate_key("anthropic", f"  {ANT} ") == ANT
    for kind, bad in [("anthropic", YT), ("youtube", ANT), ("youtube", "AIza short"),
                      ("youtube", "AIza" + "x" * 10)]:
        with pytest.raises(AppError) as e:
            validate_key(kind, bad)
        assert e.value.code == ErrorCode.VALIDATION_ERROR
    assert key_hint(ANT) == "…wxyz" and key_hint("abc") is None and key_hint(None) is None


# ---- the local-only guard ------------------------------------------------------------------
@pytest.fixture
def local(make_client, tmp_path):
    """A client that looks like the browser on this computer, with a temp .env."""
    def _make(**overrides):
        remote = make_client(env_path=tmp_path / ".env", **overrides)
        c = TestClient(remote.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50123))
        c.container = remote.container
        return c
    return _make


def test_status_is_served_to_this_computer(local):
    r = local().get("/api/v1/setup/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["youtube"] == {"configured": False, "source": None, "hint": None,
                               "environment_override": False}
    assert body["claude"]["configured"] is True  # the fake LLM counts as configured
    assert body["models"]["embedding"]["loaded"] is True
    assert body["models"]["reranker"] is None
    assert body["models"]["prepare"]["state"] == "idle"
    assert body["env_file_exists"] is False


@pytest.mark.parametrize("kwargs,headers,reason", [
    ({"client": ("192.168.1.20", 5000)}, {}, "remote_client"),
    ({"client": ("testclient", 5000)}, {}, "remote_client"),
    ({}, {"host": "evil.example:8000"}, "host"),           # DNS rebinding
    ({}, {"origin": "https://evil.example"}, "origin"),    # cross-site request
    ({}, {"origin": "http://127.0.0.1:9999"}, "origin"),   # another local app
])
def test_requests_not_from_this_computer_are_refused(local, kwargs, headers, reason):
    base = local()
    c = TestClient(base.app, base_url="http://127.0.0.1:8000",
                   client=kwargs.get("client", ("127.0.0.1", 50123)))
    for method, path in [("GET", "/api/v1/setup/status"), ("POST", "/api/v1/setup/keys")]:
        r = c.request(method, path, headers=headers,
                      json={"youtube_api_key": YT} if method == "POST" else None)
        assert r.status_code == 403, (method, r.text)
        assert r.json()["error"] == {"code": "FORBIDDEN", "message": r.json()["error"]["message"],
                                     "details": {"reason": reason}}
    assert not (base.container.settings.env_path).exists()


def test_same_origin_requests_are_allowed(local):
    c = local()
    r = c.post("/api/v1/setup/keys", json={"youtube_api_key": YT},
               headers={"origin": "http://127.0.0.1:8000"})
    assert r.status_code == 200, r.text
    r = TestClient(c.app, base_url="http://localhost:8000",
                   client=("::1", 1)).get("/api/v1/setup/status")
    assert r.status_code == 200


def test_form_posts_are_refused(local):
    c = local()
    r = c.post("/api/v1/setup/keys", data={"youtube_api_key": YT})
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "content_type"


# ---- saving keys ---------------------------------------------------------------------------
def test_saving_keys_writes_env_and_swaps_them_in_without_echoing(local, mock_http):
    c = local()
    env = c.container.settings.env_path
    env.write_text("LOG_LEVEL=INFO\n")
    assert c.container.ingestion.data_api.available is False

    r = c.post("/api/v1/setup/keys", json={"youtube_api_key": f" {YT} "})
    assert r.status_code == 200, r.text
    assert YT not in r.text and YT[:-4] not in r.text
    assert r.json()["youtube"] == {"configured": True, "source": "env_file", "hint": f"…{YT[-4:]}",
                                   "environment_override": False}
    assert env.read_text() == f"LOG_LEVEL=INFO\nYOUTUBE_API_KEY={YT}\n"
    # the running client uses the new key at once (sent as a header, not in the URL)
    Channel(mock_http, [V1])
    r = c.post("/api/v1/setup/test/youtube", json={})
    assert r.status_code == 200 and r.json()["channel_title"] == "Kanal"
    sent = mock_http.requests[-1]
    assert sent.headers["x-goog-api-key"] == YT and "key" not in sent.url.params

    r = c.post("/api/v1/setup/keys", json={"clear": ["youtube"]})
    assert r.json()["youtube"]["configured"] is False
    assert env.read_text() == "LOG_LEVEL=INFO\n"
    assert c.container.ingestion.data_api.available is False


def test_saving_a_claude_key_configures_the_real_client(local, tmp_path, monkeypatch):
    monkeypatch.setattr("app.llm.claude.sdk_credentials_available", lambda: False)
    llm = ClaudeClient(None)
    assert not llm.configured and llm.credential_source is None
    c = local()
    c.container.llm = llm  # the real client, not the fake
    r = c.post("/api/v1/setup/keys", json={"anthropic_api_key": ANT})
    assert r.status_code == 200, r.text
    assert llm.configured and llm.credential_source == "api_key"
    claude = r.json()["claude"]
    assert claude["configured"] and claude["source"] == "env_file" and claude["hint"] == "…wxyz"
    assert ANT not in r.text


def test_bad_keys_are_refused_and_nothing_is_written(local):
    c = local()
    for body in [{"youtube_api_key": "not a key"}, {"anthropic_api_key": YT}, {},
                 {"clear": ["github"]}, {"youtube_api_key": "AIza" + "x" * 500}]:
        r = c.post("/api/v1/setup/keys", json=body)
        assert r.status_code == 422, (body, r.text)
    assert not c.container.settings.env_path.exists()


def test_environment_variable_is_reported_as_overriding(local, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", YT)
    c = local(youtube_api_key=YT)
    yt = c.get("/api/v1/setup/status").json()["youtube"]
    assert yt["source"] == "environment" and yt["environment_override"] is True


# ---- connection tests ----------------------------------------------------------------------
def test_claude_test_makes_one_small_recorded_call(local, fake_llm):
    fake_llm.handler = lambda req: {"ok": True}
    c = local()
    r = c.post("/api/v1/setup/test/claude", json={})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    (req,) = fake_llm.requests
    assert req.purpose == "healthcheck" and req.model == c.container.settings.llm_fast_model
    (row,) = c.get("/api/v1/stats/usage").json()["by_model"]
    assert row["purpose"] == "healthcheck" and row["calls"] == 1


def test_claude_test_reports_errors(local, fake_llm):
    fake_llm.raise_next = AppError(ErrorCode.LLM_AUTH, "invalid x-api-key", http_status=401)
    r = local().post("/api/v1/setup/test/claude", json={})
    assert r.status_code == 401 and r.json()["error"]["code"] == "LLM_AUTH"


def test_youtube_test_without_key(local):
    r = local().post("/api/v1/setup/test/youtube", json={})
    assert r.json()["error"]["code"] == "API_KEY_MISSING"


def test_youtube_test_reports_a_bad_key(local, mock_http):
    mock_http.on("/channels", lambda req: httpx.Response(400, json={"error": {
        "code": 400, "errors": [{"reason": "keyInvalid"}], "message": "API key not valid."}}))
    r = local(youtube_api_key="AIza" + "C" * 35).post("/api/v1/setup/test/youtube", json={})
    assert r.json()["error"]["code"] == "API_KEY_INVALID"


def test_transcript_test_for_a_video_and_a_channel(local, mock_http, fake_provider):
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    c = local(youtube_api_key=YT)
    r = c.post("/api/v1/setup/test/transcript", json={"url": f"https://youtu.be/{V1}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["video_id"] == V1 and body["segments"] > 0 and len(body["sample"]) <= 3
    assert body["language"] == "tr"

    Channel(mock_http, [V1])
    fake_provider.set(V1, raw_from_fixture("transcript_tr.json", V1))
    r = c.post("/api/v1/setup/test/transcript",
               json={"url": f"https://www.youtube.com/channel/{CHAN}"})
    assert r.status_code == 200 and r.json()["title"] == f"Video {V1}"
    # a test fetch stores nothing
    from app.db.models import Video
    with c.container.session_factory() as db:
        assert db.query(Video).count() == 0


def test_transcript_test_surfaces_a_block(local, fake_provider):
    fake_provider.set(V1, AppError(ErrorCode.BLOCKED, "YouTube is blocking requests"))
    r = local().post("/api/v1/setup/test/transcript", json={"url": f"https://youtu.be/{V1}"})
    assert r.json()["error"]["code"] == "BLOCKED"
    assert local().post("/api/v1/setup/test/transcript", json={}).status_code == 422


def test_prepare_models_runs_in_the_background(local):
    c = local()
    r = c.post("/api/v1/setup/models/prepare", json={})
    assert r.status_code == 200
    for _ in range(100):
        state = c.get("/api/v1/setup/status").json()["models"]["prepare"]
        if state["state"] != "running":
            break
        time.sleep(0.02)
    assert state["state"] == "done" and state["error"] is None


def test_update_env_file_drops_a_notepad_bom(tmp_path):
    p = tmp_path / ".env"
    p.write_bytes(b"\xef\xbb\xbfYOUTUBE_API_KEY=old\n")
    update_env_file(p, {"YOUTUBE_API_KEY": "new"})
    assert p.read_bytes() == b"YOUTUBE_API_KEY=new\n"
