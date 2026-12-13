"""Phase 7, the free default: excerpt answers without a model, the reranker abstention gate,
keyword topic labels, the local Ollama engine and the answer-engine switch on the setup page.

No test here talks to a real model: Ollama is an httpx MockTransport, the reranker a fake.
"""

import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import AppError, ErrorCode
from app.llm.base import LLMRequest
from app.llm.claude import ClaudeClient
from app.llm.ollama import OllamaClient
from app.llm.router import LLMRouter
from app.rag.extractive import (
    chosen_passages,
    extractive_answer,
    followup_query,
    gate_closed,
    recheck_followup,
)
from app.rag.keywords import keyword_topics
from app.rag.retrieval import Candidate, EvidenceBlock, RetrievalResult

from .test_chat_api import AI_TALK, COOKING_TALK, V1, V2, _ask, _conv, _persona, _upload

OLLAMA = "http://127.0.0.1:11434"


# ---- a fake local Ollama ------------------------------------------------------------------
class FakeOllama:
    """Answers /api/tags and /api/chat; `reply` decides what /api/chat returns."""

    def __init__(self):
        self.models = ["qwen2.5:7b"]
        self.requests: list[dict] = []
        self.reply = lambda body: httpx.Response(200, json={
            "message": {"role": "assistant", "content": json.dumps({"ok": True})},
            "done_reason": "stop", "prompt_eval_count": 30, "eval_count": 5})
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})
        body = json.loads(request.content)
        self.requests.append(body)
        return self.reply(body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def fake_llm(ollama):
    """Overrides conftest's FakeLLM: the real router, as the app builds it (free by default)."""
    return LLMRouter("none", ClaudeClient(None, sdk_credentials=False),
                     OllamaClient(OLLAMA, "", client=ollama.client()))


def _req(**kw) -> LLMRequest:
    return LLMRequest(purpose="answer", model="claude-opus-5-5", system="sys",
                      messages=[{"role": "user", "content": "q"}],
                      schema={"type": "object"}, **kw)


# ---- follow-ups without a model -------------------------------------------------------------
def test_followup_query_joins_only_follow_ups():
    hist = [("user", "Uzaktan çalışmaya neden ara verdin?"), ("assistant", "…")]
    assert followup_query([], "Peki hangi günler?") == "Peki hangi günler?"
    assert followup_query(hist, "Peki hangi günler evden çalışıyorsun?").startswith("Uzaktan")
    assert followup_query(hist, "Bir sonraki hedefin ne?").startswith("Uzaktan")  # short
    long_q = "Kariyerinin başında hangi programlama dillerini öğrenmeyi tavsiye edersin?"
    assert followup_query(hist, long_q) == long_q
    assert followup_query([("user", "How did you learn German?")],
                          "And what would you do differently in the first month of it?"
                          ).startswith("How did")


class ScoreTable:
    """A fake cross-encoder: the score of the first listed word found in both the query and
    the passage, else `default` (unrelated)."""

    name = "fake-reranker"

    def __init__(self, table: dict[str, float], default: float = -10.0, fail=False):
        self.table, self.default, self.fail, self.calls = table, default, fail, []

    def scores(self, query, passages):
        self.calls.append(query)
        if self.fail:
            raise AppError(ErrorCode.EMBEDDING_ERROR, "model missing")
        return [next((s for w, s in self.table.items() if w in p.lower() and w in query.lower()),
                     self.default) for p in passages]


def _block(sid, text, rerank=None, language="tr") -> EvidenceBlock:
    return EvidenceBlock(sid=sid, chunk_ids=[sid], video_id="v" + sid, youtube_video_id=None,
                         video_title="t", published_at=None, start=0.0, end=10.0, text=text,
                         language=language, score=0.5, rerank=rerank)


def _result(blocks, best=None) -> RetrievalResult:
    cands = [] if best is None else [Candidate(chunk=None, rerank_score=best)]
    return RetrievalResult(query="q", candidates=cands, evidence=blocks, indexed_chunks=9)


def test_recheck_drops_passages_the_bare_question_does_not_match():
    s = Settings(_env_file=None)
    res = _result([_block("S1", "uzaktan çalışma pazartesi", 3.0), _block("S2", "kahve", 2.0)], 3.0)
    recheck_followup(ScoreTable({"pazartesi": -2.0}), "Pazartesi mi?", res, s)
    assert [b.sid for b in res.evidence] == ["S1"] and res.evidence[0].rerank == -2.0

    res = _result([_block("S1", "uzaktan çalışma", 3.0)], 3.0)
    recheck_followup(ScoreTable({}), "Hangi partiyi destekliyorsun?", res, s)
    assert res.evidence == [] and gate_closed(res, s)

    res = _result([_block("S1", "x", 3.0)], 3.0)  # a failing reranker changes nothing
    recheck_followup(ScoreTable({}, fail=True), "q", res, s)
    recheck_followup(None, "q", res, s)
    assert len(res.evidence) == 1


def test_gate_and_passage_choice():
    s = Settings(_env_file=None, min_rerank_score=-6.0, extractive_margin=4.0,
                 extractive_max_passages=2)
    assert gate_closed(_result([]), s)
    assert gate_closed(_result([_block("S1", "a", -7.0)], -7.0), s)
    assert not gate_closed(_result([_block("S1", "a", -5.0)], -5.0), s)
    assert not gate_closed(_result([_block("S1", "a")]), s)  # no reranker: no score gate

    blocks = [_block("S1", "a", 1.0), _block("S2", "b", 4.5), _block("S3", "c", 0.2),
              _block("S4", "d", 3.0)]
    assert [b.sid for b in chosen_passages(blocks, s)] == ["S2", "S4"]  # S3 below 4.5 − 4
    # a passage in the other language than the question gets the lower cross-lingual bar
    en = _result([_block("S1", "I learned German with Anki.", -7.7, language="en")], -7.7)
    assert gate_closed(en, s, "en") and not gate_closed(en, s, "tr")
    assert gate_closed(_result([_block("S1", "x", -9.0, language="en")], -9.0), s, "tr")
    assert chosen_passages(en.evidence, s, "tr") == en.evidence
    mixed = _result([_block("S1", "x", -6.5, language="en"), _block("S2", "y", -8.0)], -6.5)
    assert gate_closed(mixed, s, "en")  # the best (same-language) passage decides
    unscored = [_block(f"S{i}", "x") for i in range(5)]
    assert [b.sid for b in chosen_passages(unscored, s)] == ["S0", "S1"]


def test_extractive_answer_quotes_verbatim_or_abstains():
    s = Settings(_env_file=None)
    text = "Sabahları altıda kalkıyorum çünkü en verimli saatlerim onlar."
    ans = extractive_answer(_result([_block("S1", text, 2.0)], 2.0), s, "tr")
    assert not ans.abstained and ans.flags == {"extractive": 1}
    [claim] = ans.claims
    assert (claim.type, claim.text, claim.quote, claim.source_ids, claim.quote_verified) == \
        ("excerpt", text, text, ["S1"], True)

    ans = extractive_answer(_result([_block("S1", text, -9.0)], -9.0), s, "en")
    assert ans.abstained and ans.claims == [] and ans.language == "en"
    assert ans.flags == {"evidence_gate": 1, "extractive": 1}
    assert extractive_answer(_result([_block("S1", text)]), s, "tr").flags == \
        {"extractive": 1, "no_reranker": 1}


# ---- free chat, end to end --------------------------------------------------------------------
def test_free_chat_answers_with_excerpts_and_abstains_on_new_topics(make_client, ollama):
    rr = ScoreTable({"yapay zeka": 3.0, "menemen": 3.0})
    client = make_client(reranker=rr, rerank_model="fake")
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    _upload(client, p["id"], COOKING_TALK, V2, "Menemen")
    assert client.get("/api/v1/health").json()["answer_engine"] == "none"
    conv = _conv(client, p["id"])

    msg = _ask(client, conv["id"], "Yapay zeka hakkında ne düşünüyorsun?").json()
    msg = msg["assistant_message"]
    assert not msg["abstained"] and msg["flags"] == {"extractive": 1}
    assert {c["type"] for c in msg["claims"]} == {"excerpt"}
    all_lines = " ".join(AI_TALK + COOKING_TALK)
    for c in msg["claims"]:
        assert c["quote"] in all_lines or all(line in all_lines for line in c["quote"].split("\n"))

    # short, self-contained new question: searched with the previous one, then re-checked alone
    msg = _ask(client, conv["id"], "Hangi partiyi destekliyorsun?").json()["assistant_message"]
    assert msg["abstained"] and msg["claims"] == []
    assert rr.calls[-1] == "Hangi partiyi destekliyorsun?"
    assert ollama.requests == []  # free mode never calls a model


# ---- keyword topic labels ------------------------------------------------------------------
def test_keyword_topics_are_distinctive_and_the_summary_is_verbatim():
    docs = {
        "a": "Kahve içmeyi çok seviyorum. Sabah kahvesi olmadan güne başlayamam. Ama saat ikiden "
             "sonra kahve yok, yoksa gece uykuya dalamıyorum. Kahveyi bırakınca uyku düzeldi.",
        "b": "Bisiklet turumda İzmir'e kadar sürdüm. Bisiklet ile her gün yüz kilometre yaptım. "
             "İzmir yolunda rüzgar çok zorladı ama bisiklet turu harikaydı.",
        "c": "Today I review every pull request myself. A pull request without tests is not "
             "merged. Code review is where juniors learn the most about code.",
    }
    out = keyword_topics(docs)
    assert set(out) == set(docs)
    assert any(t.lower().startswith("kahve") for t in out["a"].topics)
    assert any("isiklet" in t.lower() for t in out["b"].topics)
    assert any("pull request" in t.lower() for t in out["c"].topics)
    for vid, kw in out.items():
        assert 1 <= len(kw.topics) <= 4
        core = kw.excerpt.strip("…").strip()
        assert core and core in re.sub(r"\s+", " ", docs[vid])  # never paraphrased
    assert keyword_topics({}) == {}


# ---- the router -------------------------------------------------------------------------
def test_router_none_is_free_and_never_calls_a_model(fake_llm, ollama):
    r = fake_llm
    assert (r.active, r.provider, r.configured, r.free) == ("none", "none", False, True)
    with pytest.raises(AppError) as e:
        r.complete_json(_req())
    assert e.value.code == ErrorCode.LLM_NOT_CONFIGURED
    with pytest.raises(AppError):
        r.select("gpt")
    r.select("ollama")
    assert r.configured is False  # no model chosen yet
    r.ollama.set_model(" qwen2.5:7b ")
    res = r.complete_json(_req())
    assert ollama.requests[-1]["model"] == "qwen2.5:7b"  # the Claude model name is replaced
    assert (res.provider, res.model, res.cost_usd, r.free) == ("ollama", "ollama:qwen2.5:7b", 0.0,
                                                                True)
    r.select("claude")
    assert (r.provider, r.configured, r.free) == ("anthropic", False, False)


# ---- the Ollama client -------------------------------------------------------------------
def test_ollama_request_shape_and_usage(ollama):
    c = OllamaClient(OLLAMA + "/", "qwen2.5:7b", num_ctx=4096, client=ollama.client())
    res = c.complete_json(_req(max_tokens=16000))
    body = ollama.requests[-1]
    assert body["stream"] is False and body["format"] == {"type": "object"}
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["options"] == {"temperature": 0, "num_ctx": 4096, "num_predict": 4096}
    assert res.data == {"ok": True} and (res.usage.input_tokens, res.usage.output_tokens) == (30, 5)
    assert c.installed_models() == ["qwen2.5:7b"]


@pytest.mark.parametrize("reply,code", [
    (lambda b: httpx.Response(404, json={"error": "model not found"}), ErrorCode.LLM_NOT_CONFIGURED),
    (lambda b: httpx.Response(500, text="boom"), ErrorCode.LLM_ERROR),
    (lambda b: httpx.Response(200, text="not json"), ErrorCode.LLM_BAD_OUTPUT),
    (lambda b: httpx.Response(200, json={"message": {"content": "{\"a\": 1"}}),
     ErrorCode.LLM_BAD_OUTPUT),
    (lambda b: httpx.Response(200, json={"message": {"content": "[1, 2]"}}),
     ErrorCode.LLM_BAD_OUTPUT),
    (lambda b: httpx.Response(200, json={"message": {"content": "{\"a\""}, "done_reason": "length"}),
     ErrorCode.LLM_TRUNCATED),
])
def test_ollama_errors_are_mapped(ollama, reply, code):
    ollama.reply = reply
    c = OllamaClient(OLLAMA, "qwen2.5:7b", client=ollama.client())
    with pytest.raises(AppError) as e:
        c.complete_json(_req())
    assert e.value.code == code


def test_ollama_not_running_or_not_chosen(ollama):
    ollama.down = True
    c = OllamaClient(OLLAMA, "qwen2.5:7b", client=ollama.client())
    for call in (lambda: c.complete_json(_req()), c.installed_models):
        with pytest.raises(AppError) as e:
            call()
        assert e.value.code == ErrorCode.LLM_UNAVAILABLE and e.value.http_status == 503
    with pytest.raises(AppError) as e:
        OllamaClient(OLLAMA, "", client=ollama.client()).complete_json(_req())
    assert e.value.code == ErrorCode.LLM_NOT_CONFIGURED


# ---- choosing the engine on the setup page ---------------------------------------------
@pytest.fixture
def local(make_client, tmp_path):
    remote = make_client(env_path=tmp_path / ".env")
    c = TestClient(remote.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50123))
    c.container = remote.container
    return c


def test_engine_status_and_switching(local, ollama):
    env = local.container.settings.env_path
    eng = local.get("/api/v1/setup/status").json()["engine"]
    assert eng == {"provider": "none", "free": True, "ready": True,
                   "ollama": {"url": OLLAMA, "model": "", "running": True,
                              "models": ["qwen2.5:7b"]}}

    for body, field in [({"provider": "ollama"}, "ollama_model"),
                        ({"provider": "ollama", "ollama_model": "x; rm -rf /"}, "ollama_model")]:
        r = local.post("/api/v1/setup/engine", json=body)
        assert r.status_code == 422 and r.json()["error"]["details"]["field"] == field
    assert local.post("/api/v1/setup/engine", json={"provider": "gpt"}).status_code == 422
    # Claude is never switched on without a key, and nothing is written
    r = local.post("/api/v1/setup/engine", json={"provider": "claude"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "LLM_NOT_CONFIGURED"
    assert not env.exists()

    r = local.post("/api/v1/setup/engine", json={"provider": "ollama", "ollama_model": "qwen2.5:7b"})
    assert r.status_code == 200, r.text
    assert r.json()["engine"]["provider"] == "ollama" and r.json()["engine"]["ready"] is True
    assert "LLM_PROVIDER=ollama\n" in env.read_text() and "OLLAMA_MODEL=qwen2.5:7b" in env.read_text()
    health = local.get("/api/v1/health").json()
    assert (health["answer_engine"], health["answer_engine_ready"]) == ("ollama", True)

    r = local.post("/api/v1/setup/engine", json={"provider": "none"})
    assert r.json()["engine"]["provider"] == "none" and "LLM_PROVIDER=none" in env.read_text()

    ollama.down = True
    eng = local.get("/api/v1/setup/status").json()["engine"]
    assert eng["ollama"]["running"] is False and eng["ollama"]["models"] == []


def test_ollama_connection_test_is_free(local, ollama, monkeypatch):
    import app.setup_service as svc
    real = svc.OllamaClient
    monkeypatch.setattr(svc, "OllamaClient",
                        lambda url, model, **kw: real(url, model, client=ollama.client(), **kw))
    r = local.post("/api/v1/setup/test/ollama", json={"provider": "ollama",
                                                       "ollama_model": "qwen2.5:7b"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["cost_usd"] == 0.0
    assert ollama.requests[-1]["options"]["num_ctx"] == 2048
    r = local.post("/api/v1/setup/test/ollama", json={"provider": "ollama"})
    assert r.status_code == 422


def test_local_model_failures_fall_back_to_excerpts(make_client, ollama, fake_llm):
    client = make_client(reranker=ScoreTable({"yapay zeka": 3.0}), rerank_model="fake")
    fake_llm.select("ollama")
    fake_llm.ollama.set_model("qwen2.5:1.5b")
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    conv = _conv(client, p["id"])
    q = "Yapay zeka hakkında ne düşünüyorsun?"

    def answer(data):
        return lambda body: httpx.Response(200, json={
            "message": {"content": json.dumps(data)}, "done_reason": "stop"})
    # a small model's typical slip: abstain=true while citing sources
    ollama.reply = answer({"answer_language": "tr", "abstain": True, "followups": [],
                           "claims": [{"type": "direct", "text": "x", "source_ids": ["S1"],
                                       "quote": ""}]})
    for reply in (ollama.reply, lambda body: httpx.Response(500, text="boom"),
                  lambda body: httpx.Response(200, json={"message": {"content": "{"},
                                                         "done_reason": "length"})):
        ollama.reply = reply
        msg = _ask(client, conv["id"], q).json()["assistant_message"]
        assert not msg["abstained"] and msg["flags"]["model_fallback"] == 1
        assert {c["type"] for c in msg["claims"]} == {"excerpt"}

    # a clean abstention from the model is respected
    ollama.reply = answer({"answer_language": "tr", "abstain": True, "claims": [],
                           "followups": []})
    msg = _ask(client, conv["id"], q).json()["assistant_message"]
    assert msg["abstained"] and "model_fallback" not in msg["flags"]

    # a setup problem is reported, not hidden: Ollama not running
    ollama.down = True
    r = _ask(client, conv["id"], q)
    assert r.status_code == 503 and r.json()["error"]["code"] == "LLM_UNAVAILABLE"
