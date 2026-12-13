"""Phase 3 end to end: subtitle upload → chunks + embeddings + FTS → retrieval → chat.

Uses the deterministic HashingEmbedder and FakeLLM from conftest (no network). The fake
"model" cites [S1] and quotes the first words of the evidence, so the full validation and
citation path runs exactly as it would with Claude.
"""

import re

from app.db.models import Chunk
from app.errors import AppError, ErrorCode
from app.rag.validation import ABSTAIN_TEXT

V1, V2, V3 = "AbCdEfGhIj0", "ZyXwVuTsRq9", "QqQqQqQqQq1"

AI_TALK = [
    "Bugün yapay zeka ve yazılım geliştirme hakkında konuşacağız.",
    "Bence yapay zeka yazılımcıların işini bitirmeyecek ama işin doğası çok değişecek.",
    "Özellikle junior pozisyonlar için bu ciddi bir risk, çünkü basit görevler otomatikleşiyor.",
    "Kod yazmak yerine sistem tasarımı ve ürün düşüncesi daha önemli hale gelecek.",
]
COOKING_TALK = [
    "Bu videoda menemen tarifimi paylaşıyorum.",
    "Domatesleri önce yağda iyice pişirmek gerekiyor, yumurtayı en son ekliyorum.",
    "Soğanlı mı soğansız mı tartışmasına hiç girmeyeceğim.",
]
EN_TALK = [
    "Today I want to talk about raising a seed round for a startup.",
    "My advice is to talk to fifty investors before you accept the first term sheet.",
]


def _srt(lines, step=20):
    out = []
    for i, line in enumerate(lines):
        a, b = i * step, i * step + step
        out.append(f"{i + 1}\n00:{a // 60:02d}:{a % 60:02d},000 --> 00:{b // 60:02d}:{b % 60:02d},000\n{line}\n")
    return "\n".join(out)


def _persona(client, name="Ayşe", **kw):
    r = client.post("/api/v1/personas", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, pid, lines, yt, title, language="tr"):
    r = client.post(f"/api/v1/personas/{pid}/sources/subtitle",
                    files={"file": (f"{yt}.srt", _srt(lines).encode(), "text/plain")},
                    data={"language": language, "title": title, "youtube_url": yt,
                          "rights_confirmed": "true"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "indexed"
    return r.json()


def _kb(client, **persona_kw):
    p = _persona(client, **persona_kw)
    v1 = _upload(client, p["id"], AI_TALK, V1, "Yapay zeka ve yazılımcılar")
    v2 = _upload(client, p["id"], COOKING_TALK, V2, "Menemen tarifi")
    return p, v1, v2


def _conv(client, pid):
    r = client.post(f"/api/v1/personas/{pid}/conversations", json={})
    assert r.status_code == 201, r.text
    return r.json()


def _ask(client, cid, content, **kw):
    return client.post(f"/api/v1/conversations/{cid}/messages", json={"content": content, **kw})


def citing_handler(quote_from_evidence=True, claim_type="direct"):
    """A fake answer model that cites S1, quoting its first 8 words."""
    def handler(req):
        if req.purpose == "rewrite":
            return {"query": "yapay zeka junior yazılımcılar"}
        evidence = req.messages[-1]["content"]
        s1 = re.search(r"\[S1\][^\n]*\n([^\n]+)", evidence).group(1)
        quote = " ".join(s1.split()[:8]) if quote_from_evidence else "AI will replace everyone"
        return {"answer_language": "tr", "abstain": False,
                "claims": [{"type": claim_type, "text": "Yapay zekanın işimizi bitireceğini düşünmüyorum.",
                            "source_ids": ["S1"], "quote": quote},
                           {"type": "interpretation", "text": "Juniorlar için risk görüyorum.",
                            "source_ids": ["S1", "S9"], "quote": ""}],
                "followups": ["Junior geliştiriciler ne yapmalı?"]}
    return handler


# ---- indexing & retrieval ----------------------------------------------------------------
def test_upload_creates_chunks_embeddings_and_stats(client):
    p, v1, _ = _kb(client)
    db = client.container.session_factory()
    chunks = db.query(Chunk).filter_by(persona_id=p["id"]).all()
    assert chunks and all(c.embedding and c.embedding_model == "hashing-char3-512" for c in chunks)
    assert v1["id"] in {c.video_id for c in chunks}
    assert all(c.language_code == "tr" and c.start_s < c.end_s for c in chunks)
    db.close()
    stats = client.get(f"/api/v1/personas/{p['id']}").json()["stats"]
    assert stats["chunks_total"] == len(chunks) and stats["by_status"] == {"indexed": 2}


def test_search_ranks_relevant_video_first_with_timestamp_links(make_client):
    client = make_client(retrieval_mode="hybrid")
    p, v1, _ = _kb(client)
    r = client.get(f"/api/v1/personas/{p['id']}/search", params={"q": "junior yazılımcılar için risk"})
    assert r.status_code == 200, r.text
    body = r.json()
    top = body["evidence_blocks"][0]
    assert top["video_id"] == v1["id"] and "junior" in top["text"]
    assert top["url"].startswith(f"https://www.youtube.com/watch?v={V1}&t=")
    assert body["candidates"][0]["keyword_rank"] is not None


def test_turkish_inflections_match_via_prefix_search(make_client):
    client = make_client(retrieval_mode="hybrid")  # keyword search is opt-in since Phase 5
    p, v1, _ = _kb(client)
    # "yazılımcılarımızın" never occurs; prefix "yazil" must still hit the AI video via FTS
    body = client.get(f"/api/v1/personas/{p['id']}/search",
                      params={"q": "yazılımcılarımızın geleceği"}).json()
    kw_hits = [c for c in body["candidates"] if c["keyword_rank"] is not None]
    assert kw_hits and all(c["video_id"] == v1["id"] for c in kw_hits)


def test_default_dense_mode_ranks_relevant_video_first(client):
    p, v1, _ = _kb(client)
    body = client.get(f"/api/v1/personas/{p['id']}/search",
                      params={"q": "junior yazılımcılar için risk"}).json()
    assert body["evidence_blocks"][0]["video_id"] == v1["id"]
    assert all(c["keyword_rank"] is None for c in body["candidates"])  # FTS not consulted


def test_keyword_weight_scales_the_keyword_contribution(make_client):
    from app.rag.retrieval import RRF_K
    client = make_client(retrieval_mode="keyword", keyword_weight=0.5)
    p, _, _ = _kb(client)
    top = client.get(f"/api/v1/personas/{p['id']}/search",
                     params={"q": "junior yazılımcılar"}).json()["candidates"][0]
    assert top["dense_rank"] is None and top["keyword_rank"] == 1
    assert abs(top["rrf"] - 0.5 / (RRF_K + 1)) < 1e-5


class WordReranker:
    """Scores a passage by whether it contains a word: lets a test force an order."""
    name = "fake-reranker"

    def __init__(self, word, fail=False):
        self.word, self.fail, self.calls = word, fail, 0

    def scores(self, query, passages):
        from app.errors import AppError, ErrorCode
        self.calls += 1
        if self.fail:
            raise AppError(ErrorCode.EMBEDDING_ERROR, "model missing")
        return [1.0 if self.word in p.lower() else 0.0 for p in passages]


def test_reranker_reorders_the_top_candidates(make_client):
    rr = WordReranker("menemen")
    client = make_client(reranker=rr, rerank_model="fake", rerank_candidates=20)
    p, _, v2 = _kb(client)
    body = client.get(f"/api/v1/personas/{p['id']}/search",
                      params={"q": "junior yazılımcılar için risk"}).json()
    # the dense winner is the AI video, but the (fake) cross-encoder prefers the recipe
    assert rr.calls == 1 and body["evidence_blocks"][0]["video_id"] == v2["id"]
    assert body["candidates"][0]["rerank_score"] == 1.0


def test_reranker_failure_falls_back_to_fused_order(make_client):
    client = make_client(reranker=WordReranker("menemen", fail=True), rerank_model="fake")
    p, v1, _ = _kb(client)
    body = client.get(f"/api/v1/personas/{p['id']}/search",
                      params={"q": "junior yazılımcılar için risk"}).json()
    assert body["evidence_blocks"][0]["video_id"] == v1["id"]
    assert body["rerank_error"] == "EMBEDDING_ERROR"
    assert all(c["rerank_score"] is None for c in body["candidates"])


def test_retrieval_is_isolated_per_persona(client):
    a, _, _ = _kb(client)
    b = _persona(client, name="Başkası")
    _upload(client, b["id"], EN_TALK, V3, "Fundraising", language="en")
    for pid, forbidden in ((a["id"], V3), (b["id"], V1)):
        body = client.get(f"/api/v1/personas/{pid}/search",
                          params={"q": "yapay zeka investors seed round menemen"}).json()
        assert all(e["youtube_video_id"] != forbidden for e in body["evidence_blocks"])


def test_search_filters_by_video_and_language(client, fake_llm):
    p, v1, v2 = _kb(client)
    _upload(client, p["id"], EN_TALK, V3, "Fundraising", language="en")
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    r = _ask(client, conv["id"], "Yapay zeka hakkında ne düşünüyorsun?",
             filters={"video_ids": [v2["id"]]})
    ev = r.json()["assistant_message"]
    # only the cooking video may be cited when the filter says so
    assert {s["video_id"] for s in ev["sources"]} <= {v2["id"]}
    r = _ask(client, conv["id"], "What about fundraising?", filters={"languages": ["en"]})
    srcs = r.json()["assistant_message"]["sources"]
    assert srcs and {s["youtube_video_id"] for s in srcs} == {V3}


def test_adjacent_chunks_merge_into_one_evidence_block(make_client):
    client = make_client(chunk_target_words=12, chunk_overlap_segments=0, retrieval_max_per_video=3)
    p = _persona(client)
    _upload(client, p["id"], AI_TALK, V1, "Yapay zeka")
    body = client.get(f"/api/v1/personas/{p['id']}/search",
                      params={"q": "yapay zeka yazılımcı junior risk sistem tasarımı", "k": 6}).json()
    blocks = body["evidence_blocks"]
    assert len(body["selected"]) == 3  # max 3 chunks per video
    # every selected chunk ends up in exactly one block; neighbours were merged
    assert sorted(cid for b in blocks for cid in b["chunk_ids"]) == sorted(body["selected"])
    assert any(len(b["chunk_ids"]) > 1 for b in blocks)
    spans = sorted((b["start"], b["end"]) for b in blocks)
    assert all(a_end <= b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:]))


def test_reindex_and_delete_video_keep_indexes_consistent(client):
    p, v1, v2 = _kb(client)
    before = client.get(f"/api/v1/personas/{p['id']}").json()["stats"]["chunks_total"]
    r = client.post(f"/api/v1/personas/{p['id']}/reindex")
    assert r.status_code == 200 and r.json()["videos"] == 2 and r.json()["chunks"] == before
    assert client.delete(f"/api/v1/videos/{v2['id']}").status_code == 204
    body = client.get(f"/api/v1/personas/{p['id']}/search", params={"q": "menemen domates"}).json()
    assert all(c["video_id"] == v1["id"] for c in body["candidates"])


# ---- chat ---------------------------------------------------------------------------------
def test_ask_returns_validated_cited_answer(client, fake_llm):
    p, v1, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    r = _ask(client, conv["id"], "Yapay zeka yazılımcıların işini bitirecek mi?")
    assert r.status_code == 200, r.text
    msg = r.json()["assistant_message"]
    assert not msg["abstained"] and msg["language"] == "tr"
    direct, interp = msg["claims"]
    assert direct["type"] == "direct" and direct["quote_verified"] and direct["source_ids"] == ["S1"]
    assert interp["source_ids"] == ["S1"]  # hallucinated S9 removed
    assert msg["flags"] == {"unknown_source": 1}
    src = msg["sources"][0]
    assert src["sid"] == "S1" and src["youtube_video_id"] == V1 and "&t=" in src["url"]
    assert msg["followups"] == ["Junior geliştiriciler ne yapmalı?"]
    assert msg["usage"]["llm_calls"] == 1 and msg["usage"]["cost_usd"] > 0

    # the request we sent: persona system prompt, evidence as data, structured output
    req = fake_llm.answer_requests()[0]
    assert req.model == "claude-opus-5-5" and req.allow_fallback and req.schema
    assert "Ayşe" in req.system and "<evidence>" in req.messages[-1]["content"]

    detail = client.get(f"/api/v1/conversations/{conv['id']}").json()
    assert detail["title"].startswith("Yapay zeka") and detail["message_count"] == 2
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][1]["claims"] == msg["claims"]


def test_fabricated_quote_is_downgraded(client, fake_llm):
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler(quote_from_evidence=False)
    msg = _ask(client, conv["id"], "Yapay zeka işleri bitirecek mi?").json()["assistant_message"]
    assert msg["claims"][0]["type"] == "interpretation" and msg["claims"][0]["quote"] == ""
    assert msg["flags"]["quote_unverified"] == 1


def test_follow_up_is_rewritten_with_fast_model_and_history_is_sent(client, fake_llm):
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    _ask(client, conv["id"], "Yapay zeka yazılımcıları nasıl etkileyecek?")
    assert [r.purpose for r in fake_llm.requests] == ["answer"]  # no rewrite on first turn
    r = _ask(client, conv["id"], "Peki juniorlar için?")
    assert [x.purpose for x in fake_llm.requests] == ["answer", "rewrite", "answer"]
    rewrite = fake_llm.requests[1]
    assert rewrite.model == "claude-haiku-5-5" and not rewrite.allow_fallback
    assert "Peki juniorlar için?" in rewrite.messages[0]["content"]
    answer_req = fake_llm.requests[2]
    assert [m["role"] for m in answer_req.messages] == ["user", "assistant", "user"]
    assert r.json()["assistant_message"]["search_query"] == "yapay zeka junior yazılımcılar"


def test_failed_rewrite_falls_back_to_raw_question(client, fake_llm):
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    _ask(client, conv["id"], "Yapay zeka hakkında ne düşünüyorsun?")
    fake_llm.raise_next = AppError(ErrorCode.LLM_RATE_LIMITED, "slow down", http_status=429)
    r = _ask(client, conv["id"], "Juniorlar için risk var mı?")
    assert r.status_code == 200
    assert r.json()["assistant_message"]["search_query"] == "Juniorlar için risk var mı?"


def test_model_abstains_cleanly(client, fake_llm):
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = lambda req: {"answer_language": "tr", "abstain": True, "claims": [],
                                    "followups": []}
    msg = _ask(client, conv["id"], "Kripto paralar hakkında ne düşünüyorsun?").json()["assistant_message"]
    assert msg["abstained"] and msg["claims"] == [] and msg["sources"] == []
    assert msg["content"] == ABSTAIN_TEXT["tr"]


def test_evidence_gate_skips_the_llm_when_nothing_matches(make_client, fake_llm):
    client = make_client(min_dense_similarity=0.99)
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    msg = _ask(client, conv["id"], "xqzv wplk").json()["assistant_message"]
    assert msg["abstained"] and msg["flags"] == {"evidence_gate": 1}
    assert fake_llm.answer_requests() == []


def test_general_knowledge_disabled_per_persona(client, fake_llm):
    p, _, _ = _kb(client, allow_general_knowledge=False)
    assert p["allow_general_knowledge"] is False
    conv = _conv(client, p["id"])

    def handler(req):
        assert "general" in req.system.lower()
        return {"answer_language": "tr", "abstain": False, "followups": [],
                "claims": [{"type": "general", "text": "Genel bilgi.", "source_ids": [], "quote": ""}]}
    fake_llm.handler = handler
    msg = _ask(client, conv["id"], "Yapay zeka nedir?").json()["assistant_message"]
    assert msg["abstained"] and msg["claims"] == [] and msg["flags"] == {"general_not_allowed": 1}


def test_chat_errors(make_client, fake_llm):
    client = make_client()
    p = _persona(client)
    conv = _conv(client, p["id"])
    r = _ask(client, conv["id"], "Merhaba?")
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_INDEXED"
    assert _ask(client, "nope", "x").status_code == 404
    assert _ask(client, conv["id"], "").status_code == 422
    assert client.post("/api/v1/personas/nope/conversations", json={}).status_code == 404

    _upload(client, p["id"], AI_TALK, V1, "AI")
    fake_llm.raise_next = AppError(ErrorCode.LLM_REFUSED, "refused", http_status=502)
    r = _ask(client, conv["id"], "Yapay zeka?")
    assert r.status_code == 502 and r.json()["error"]["code"] == "LLM_REFUSED"
    # nothing half-written: a failed turn leaves no messages behind
    assert client.get(f"/api/v1/conversations/{conv['id']}").json()["message_count"] == 0

    # no model enabled → free excerpt mode answers instead of failing
    fake_llm.configured = False
    n = len(fake_llm.requests)
    r = _ask(client, conv["id"], "Yapay zeka?")
    assert r.status_code == 200, r.text
    assert len(fake_llm.requests) == n


def test_evidence_inspector_and_usage_stats(client, fake_llm):
    p, _, _ = _kb(client)
    conv = _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    _ask(client, conv["id"], "Yapay zeka hakkında ne düşünüyorsun?")
    msg = _ask(client, conv["id"], "Juniorlar?").json()["assistant_message"]

    ev = client.get(f"/api/v1/messages/{msg['id']}/evidence").json()
    assert ev["search_query"] == "yapay zeka junior yazılımcılar"
    assert ev["evidence_blocks"] and ev["candidates"] and ev["indexed_chunks"] > 0
    assert sorted(c["purpose"] for c in ev["llm_calls"]) == ["answer", "rewrite"]
    assert client.get(f"/api/v1/messages/{msg['id']}/evidence").status_code == 200
    user_id = client.get(f"/api/v1/conversations/{conv['id']}").json()["messages"][0]["id"]
    assert client.get(f"/api/v1/messages/{user_id}/evidence").status_code == 404

    stats = client.get("/api/v1/stats/usage", params={"persona_id": p["id"]}).json()
    by = {(x["purpose"], x["model"]): x for x in stats["by_model"]}
    assert by[("answer", "claude-opus-5-5")]["calls"] == 2
    assert by[("rewrite", "claude-haiku-5-5")]["calls"] == 1
    assert stats["assistant_messages"] == 2 and stats["avg_cost_per_answer_usd"] > 0
    other = _persona(client, name="Boş")
    empty = client.get("/api/v1/stats/usage", params={"persona_id": other["id"]}).json()
    assert empty == {"by_model": [], "total_cost_usd": 0, "assistant_messages": 0,
                     "avg_cost_per_answer_usd": None}


def test_conversation_list_and_delete(client, fake_llm):
    p, _, _ = _kb(client)
    c1, c2 = _conv(client, p["id"]), _conv(client, p["id"])
    fake_llm.handler = citing_handler()
    _ask(client, c1["id"], "Yapay zeka?")
    listed = client.get(f"/api/v1/personas/{p['id']}/conversations").json()
    assert [c["id"] for c in listed] == [c1["id"], c2["id"]]  # most recently used first
    assert client.delete(f"/api/v1/conversations/{c1['id']}").status_code == 204
    assert client.get(f"/api/v1/conversations/{c1['id']}").status_code == 404
    # deleting the persona removes its conversations too
    assert client.delete(f"/api/v1/personas/{p['id']}").status_code == 204
    assert client.get(f"/api/v1/conversations/{c2['id']}").status_code == 404


def test_health_reports_models(client):
    h = client.get("/api/v1/health").json()
    assert h["embedding_model"] == "hashing-char3-512" and h["answer_model"] == "claude-opus-5-5"
