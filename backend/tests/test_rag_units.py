"""Unit tests for the RAG building blocks (no database, no network)."""

import numpy as np
import pytest

from app.errors import AppError, ErrorCode
from app.rag.chat import guess_language
from app.rag.chunking import SegmentView, chunk_segments
from app.rag.embeddings import HashingEmbedder, l2_normalize
from app.rag.keyword_index import build_match_query
from app.rag.retrieval import EvidenceBlock
from app.rag.text import estimate_tokens, fold, keyword_terms
from app.rag.validation import ABSTAIN_TEXT, validate_answer, verify_quote


# ---- text ------------------------------------------------------------------------------
def test_fold_handles_turkish_case_and_diacritics():
    assert fold("İSTANBUL'da Işık") == "istanbul'da isik"
    assert fold("Yazılımcıların ÇÖĞÜŞ") == "yazilimcilarin cogus"
    assert fold("café naïve") == "cafe naive"


def test_keyword_terms_drop_stopwords_and_dedupe():
    assert keyword_terms("Bence yapay zeka ve yazılım, yazılım!") == ["bence", "yapay", "zeka", "yazilim"]
    assert keyword_terms("what is the AI?") == ["ai"]
    assert keyword_terms("ve bu da") == []


def test_match_query_uses_five_letter_prefixes():
    assert build_match_query("yazılımcıların geleceği") == '"yazil"* OR "gelec"*'
    assert build_match_query("AI işler") == '"ai" OR "isler"'
    assert build_match_query("ve ile") is None
    # FTS syntax from user input never reaches MATCH: only quoted alphanumeric terms
    # (operators become plain quoted terms; 1-letter tokens are dropped)
    assert build_match_query('kod" OR NEAR(x) * -yazılım') == '"kod" OR "or" OR "near" OR "yazil"*'


def test_estimate_tokens_is_conservative():
    assert estimate_tokens("a" * 300) == 100
    assert estimate_tokens("") == 1


# ---- chunking --------------------------------------------------------------------------
def _segs(n, words_each=10, dur=4.0, sentence_every=0):
    out = []
    for i in range(n):
        text = " ".join(f"w{i}_{k}" for k in range(words_each))
        if sentence_every and (i + 1) % sentence_every == 0:
            text += "."
        out.append(SegmentView(i, i * dur, i * dur + dur, text))
    return out


def test_chunks_respect_word_target_and_overlap():
    chunks = chunk_segments(_segs(40), target_words=50, max_seconds=1000, overlap=1)
    assert all(45 <= len(c.text.split()) <= 60 for c in chunks[:-1])
    for a, b in zip(chunks, chunks[1:]):
        assert b.seg_start_idx == a.seg_end_idx  # exactly one shared segment
    assert chunks[0].start == 0.0 and chunks[-1].seg_end_idx == 39
    assert [c.seq for c in chunks] == list(range(len(chunks)))


def test_chunks_respect_time_limit():
    chunks = chunk_segments(_segs(30, words_each=2, dur=10.0), target_words=500,
                            max_seconds=60, overlap=0)
    assert all(c.end - c.start <= 60 for c in chunks)
    assert chunks[1].seg_start_idx == chunks[0].seg_end_idx + 1  # no overlap


def test_chunks_prefer_sentence_boundary():
    chunks = chunk_segments(_segs(20, words_each=10, sentence_every=4), target_words=50,
                            max_seconds=1000, overlap=0)
    assert chunks[0].text.endswith(".") and chunks[0].seg_end_idx == 3


def test_chunking_edge_cases():
    assert chunk_segments([]) == []
    one = chunk_segments(_segs(1))
    assert len(one) == 1 and one[0].seg_start_idx == one[0].seg_end_idx == 0
    huge_overlap = chunk_segments(_segs(10), target_words=20, overlap=50)
    assert huge_overlap[-1].seg_end_idx == 9  # still terminates


# ---- embeddings ------------------------------------------------------------------------
def test_hashing_embedder_is_normalised_and_lexically_sensible():
    e = HashingEmbedder()
    m = e.embed_passages(["yapay zeka yazılımcıların işini değiştirecek",
                          "borsa yatırımı ve faiz oranları"])
    assert m.shape == (2, e.dim) and np.allclose(np.linalg.norm(m, axis=1), 1.0)
    q = e.embed_query("yapay zeka ve yazılımcılar")
    sims = m @ q
    assert sims[0] > sims[1]
    assert np.allclose(e.embed_query("Yapay ZEKA"), e.embed_query("yapay zeka"))
    assert e.embed_passages([]).shape == (0, e.dim)


def test_l2_normalize_zero_vector():
    assert np.all(l2_normalize(np.zeros((1, 4))) == 0)


# ---- quote verification & answer validation ---------------------------------------------
SRC = ("bence yapay zeka yazılımcıların işini bitirmeyecek ama işin doğası çok değişecek "
       "özellikle junior pozisyonlar için bu bir risk")


def _ev(sid="S1", text=SRC):
    return EvidenceBlock(sid=sid, chunk_ids=["c1"], video_id="v1", youtube_video_id="AbCdEfGhIj0",
                         video_title="T", published_at=None, start=10.0, end=40.0, text=text,
                         language="tr", score=0.1)


def test_verify_quote_exact_fuzzy_and_rejection():
    assert verify_quote("yapay zeka yazılımcıların işini bitirmeyecek", [SRC])
    assert verify_quote("Yapay zekâ, yazılımcıların işini bitirmeyecek!", [SRC])  # case/punct/â
    assert verify_quote("yapay zeka yazilimcilarin isini bitirmiyecek", [SRC])   # 1 mis-heard word
    assert not verify_quote("yapay zeka bütün yazılımcıların işini bitirecek", [SRC])
    # polarity flips are never "typos", even though they are a tiny character edit
    assert not verify_quote("yapay zeka yazılımcıların işini bitirecek", [SRC])
    assert not verify_quote("we can stop it now", ["we cant stop it now"])
    assert not verify_quote("yapay zeka yazilimcilarin isini bitirmiyecek ama isin dogasi cok "
                            "degismeyecek", [SRC])  # 2 differences in 10 words: too many
    assert not verify_quote("AI will replace all programmers", [SRC])
    assert not verify_quote("bence", [SRC])  # too short to count as a quote


def _claim(type_, text="x", ids=("S1",), quote=""):
    return {"type": type_, "text": text, "source_ids": list(ids), "quote": quote}


def _answer(*claims, abstain=False, lang="tr", followups=()):
    return {"answer_language": lang, "abstain": abstain, "claims": list(claims),
            "followups": list(followups)}


def test_valid_direct_claim_is_kept_with_verified_quote():
    a = validate_answer(_answer(_claim("direct", "Yapay zekanın işimizi bitireceğini düşünmüyorum.",
                                       quote="yapay zeka yazılımcıların işini bitirmeyecek")),
                        [_ev()], allow_general=True)
    assert not a.abstained and a.flags == {}
    assert a.claims[0].type == "direct" and a.claims[0].quote_verified


def test_unverified_quote_downgrades_to_interpretation_and_drops_quote():
    a = validate_answer(_answer(_claim("direct", "x", quote="AI will replace everyone")),
                        [_ev()], allow_general=True)
    assert a.claims[0].type == "interpretation" and a.claims[0].quote == ""
    assert a.flags == {"quote_unverified": 1}


def test_unknown_sources_removed_and_unsupported_claims_dropped():
    a = validate_answer(_answer(_claim("interpretation", "a", ids=("S1", "S7")),
                                _claim("direct", "b", ids=("S9",), quote="yapay zeka yazılımcıların"),
                                _claim("interpretation", "c", ids=())),
                        [_ev()], allow_general=True)
    assert [c.text for c in a.claims] == ["a"] and a.claims[0].source_ids == ["S1"]
    assert a.flags == {"unknown_source": 2, "unsupported_claim": 2}


def test_general_claims_rules():
    a = validate_answer(_answer(_claim("interpretation", "a"), _claim("general", "g", ids=("S1",))),
                        [_ev()], allow_general=True)
    assert a.claims[1].type == "general" and a.claims[1].source_ids == []
    assert a.flags == {"general_with_sources": 1}
    b = validate_answer(_answer(_claim("interpretation", "a"), _claim("general", "g", ids=())),
                        [_ev()], allow_general=False)
    assert [c.type for c in b.claims] == ["interpretation"] and b.flags == {"general_not_allowed": 1}


def test_abstain_removes_sourced_claims_and_adds_abstain_text():
    a = validate_answer(_answer(_claim("interpretation", "guess"), _claim("general", "bg", ids=()),
                                abstain=True), [_ev()], allow_general=True)
    assert a.abstained and [c.type for c in a.claims] == ["general"]
    assert a.text.startswith(ABSTAIN_TEXT["tr"]) and a.text.endswith("bg")


def test_only_general_claims_counts_as_abstained():
    a = validate_answer(_answer(_claim("general", "bg", ids=()), lang="en"), [_ev()],
                        allow_general=True)
    assert a.abstained and a.text.startswith(ABSTAIN_TEXT["en"])


def test_followups_deduped_and_capped():
    a = validate_answer(_answer(_claim("interpretation"), followups=["a", "a", " b ", "", "c", "d"]),
                        [_ev()], allow_general=True)
    assert a.followups == ["a", "b", "c"]


def test_schema_violation_raises():
    with pytest.raises(AppError) as ei:
        validate_answer({"claims": "nope"}, [_ev()], allow_general=True)
    assert ei.value.code == ErrorCode.LLM_BAD_OUTPUT


# ---- language guess ----------------------------------------------------------------------
@pytest.mark.parametrize("q,lang", [
    ("Yapay zeka hakkında ne düşünüyorsun?", "tr"),
    ("yapay zeka hakkinda ne dusunuyorsun", "tr"),
    ("What do you think about AI?", "en"),
    ("GPT-5", "tr"),  # falls back to the default
])
def test_guess_language(q, lang):
    assert guess_language(q, default="tr") == lang
