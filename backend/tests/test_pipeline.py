from app.ingestion.language import detect_language
from app.ingestion.pipeline import (
    Segment,
    clean_text,
    content_hash,
    dedupe_segments,
    normalize_timestamps,
    process,
)
from app.ingestion.providers.base import RawSegment

from .conftest import raw_from_fixture


# ---- cleaning ----------------------------------------------------------------------
def test_clean_text_removes_noise():
    assert clean_text("[Müzik]") == ""
    assert clean_text("[Music] hello  world [Applause]") == "hello world"
    assert clean_text("I don&#39;t know") == "I don't know"
    assert clean_text("&gt;&gt; next speaker") == "next speaker"
    assert clean_text(">> next speaker") == "next speaker"
    assert clean_text("♪ la la ♪") == "la la"
    assert clean_text("<i>italic</i> text") == "italic text"
    assert clean_text("güzel (alkış) bir gün") == "güzel bir gün"
    assert clean_text("well-known co-founder") == "well-known co-founder"  # hyphens kept


# ---- timestamps --------------------------------------------------------------------
def test_normalize_cuts_overlaps_and_keeps_order():
    raw = [RawSegment("b", 5.0, 10.0), RawSegment("a", 0.0, 7.0), RawSegment("c", 9.0, 2.0)]
    out = normalize_timestamps(raw)
    assert [s.text for s in out] == ["a", "b", "c"]
    assert (out[0].start, out[0].end) == (0.0, 5.0)  # cut at next start (was 7.0)
    assert (out[1].start, out[1].end) == (5.0, 9.0)  # cut (was 15.0)
    assert (out[2].start, out[2].end) == (9.0, 11.0)  # last keeps its duration
    for a, b in zip(out, out[1:]):
        assert a.end <= b.start


def test_normalize_handles_equal_starts_and_negative():
    out = normalize_timestamps([RawSegment("x", -1.0, 2.0), RawSegment("y", -0.5, 1.0)])
    assert all(s.start >= 0 and s.end >= s.start for s in out)


# ---- dedup -------------------------------------------------------------------------
def _segs(*texts):
    return [Segment(t, float(i), float(i + 1)) for i, t in enumerate(texts)]


def test_dedupe_exact_and_contained():
    out, removed = dedupe_segments(_segs("hello world", "Hello, world!", "world"))
    assert [s.text for s in out] == ["hello world"]
    assert removed == 2
    assert out[0].end == 3.0  # time range extended to cover merged repeats


def test_dedupe_rolling_growth():
    out, _ = dedupe_segments(_segs("bugün yapay", "bugün yapay zeka konuşacağız"))
    assert [s.text for s in out] == ["bugün yapay zeka konuşacağız"]
    assert (out[0].start, out[0].end) == (0.0, 2.0)


def test_dedupe_word_overlap_of_three_or_more():
    out, _ = dedupe_segments(_segs("one two three four five", "three four five six seven"))
    assert [s.text for s in out] == ["one two three four five", "six seven"]


def test_dedupe_keeps_two_word_overlap_on_purpose():
    # Short phrases ("bir de", "of the") legitimately repeat across lines; removing them
    # would delete real speech. Conservative by design.
    out, _ = dedupe_segments(_segs("bunu yaptık bir de", "bir de şunu deneyelim"))
    assert [s.text for s in out] == ["bunu yaptık bir de", "bir de şunu deneyelim"]


def test_dedupe_does_not_merge_substring_of_a_word():
    out, _ = dedupe_segments(_segs("yazılımcılar", "yazılım"))
    assert len(out) == 2


# ---- language ----------------------------------------------------------------------
def test_detect_language():
    tr = ("bence yapay zeka yazılımcıların işini bitirmeyecek ama işin doğası çok değişecek "
          "ve bu yüzden temel bilgisayar bilimini iyi öğrenmek şart bir de şunu söyleyeyim "
          "şirketler daha az ama daha iyi mühendis arayacak")
    en = ("I don't think it will replace programmers but it will change what we spend our "
          "time on and that is the skill I would invest in if I were starting out today so")
    assert detect_language(tr) == "tr"
    assert detect_language(en) == "en"
    assert detect_language("too short") is None


# ---- full pipeline on fixtures ------------------------------------------------------------
def test_process_turkish_fixture():
    p = process(raw_from_fixture("transcript_tr.json"))
    texts = [s.text for s in p.segments]
    assert "[Müzik]" not in " ".join(texts) and "[Alkış]" not in " ".join(texts)
    assert texts[0] == "merhaba arkadaşlar bugün yapay zeka ve yazılım"   # rolling merged
    assert texts[1] == "mühendisliği hakkında konuşacağız"                  # 3-word overlap cut
    assert texts.count("ama işin doğası çok değişecek") == 1                # exact dup merged
    assert texts[4] == "özellikle junior pozisyonlar için bu bir risk"      # >> removed
    assert p.detected_language == "tr"
    assert p.stats["language_mismatch"] is False
    assert p.stats["empty_removed"] == 3  # [Müzik], "", [Alkış]
    for a, b in zip(p.segments, p.segments[1:]):
        assert a.start <= b.start and a.end <= b.start + 1e-9


def test_process_english_fixture_and_hash_stability():
    raw = raw_from_fixture("transcript_en.json")
    p1, p2 = process(raw), process(raw)
    assert p1.content_hash == p2.content_hash == content_hash(p1.segments)
    assert "I don't think it will, at least not in the next decade." in [s.text for s in p1.segments]
    assert p1.stats["output_segments"] == 6


def test_language_mismatch_flagged():
    raw = raw_from_fixture("transcript_tr.json")
    raw.language_code = "en"  # simulate YouTube mislabelling a Turkish auto-caption
    assert process(raw).stats["language_mismatch"] is True
