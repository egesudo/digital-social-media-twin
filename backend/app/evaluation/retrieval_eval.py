"""Retrieval metrics (no LLM, free to run): does the right evidence reach the prompt?

For each answerable question, an evidence span is a time range in an expected video. A chunk
or evidence block is *relevant* when it is from that video and overlaps a span.

  hit@1, hit@3    a relevant chunk among the first 1 / 3 fused candidates
  mrr             1 / rank of the first relevant fused candidate (0 if none)
  context_recall  share of evidence spans covered by the blocks actually sent to Claude
  video_recall    share of expected videos present in those blocks
  precision       share of those blocks that are relevant
  tokens          estimated context tokens sent (cost proxy)

Abstain questions record the gate inputs (best dense score, keyword hit) so the
`min_dense_similarity` threshold can be calibrated on data instead of guessed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from statistics import mean

from ..container import Container
from ..rag.retrieval import RetrievalResult
from .dataset import Dataset, Question
from .harness import LoadedCorpus

TOL = 0.05  # seconds of slack when comparing time ranges


def overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 - TOL and a1 > b0 + TOL


@dataclass
class RetrievalCase:
    qid: str
    category: str
    answerable: bool
    expect_abstain: bool | None
    best_dense: float
    keyword_hit: bool
    hit1: float = 0.0
    hit3: float = 0.0
    mrr: float = 0.0
    context_recall: float = 0.0
    video_recall: float = 0.0
    precision: float = 0.0
    tokens: int = 0
    blocks: int = 0
    first_relevant_rank: int | None = None
    dense_rank: int | None = None     # best rank of a relevant chunk in the dense list
    keyword_rank: int | None = None   # … and in the keyword (FTS) list
    retrieved: list[str] = field(default_factory=list)  # "v03@18-52" per block, for reports


def _relevant(q: Question, key: str | None, start: float, end: float) -> bool:
    return any(e.video == key and overlaps(start, end, e.start, e.end) for e in q.evidence)


def score_case(q: Question, res: RetrievalResult, loaded: LoadedCorpus) -> RetrievalCase:
    key_of = loaded.key_by_db_id.get
    case = RetrievalCase(
        qid=q.id, category=q.category, answerable=q.answerable, expect_abstain=q.expect_abstain,
        best_dense=round(res.best_dense, 4),
        keyword_hit=any(c.keyword_rank for c in res.candidates),
        tokens=sum(len(e.text) // 4 for e in res.evidence), blocks=len(res.evidence),
        retrieved=[f"{key_of(e.video_id)}@{e.start:.0f}-{e.end:.0f}" for e in res.evidence])
    if not q.answerable:
        return case

    for rank, cand in enumerate(res.candidates, 1):
        ch = cand.chunk
        if _relevant(q, key_of(ch.video_id), ch.start_s, ch.end_s):
            case.first_relevant_rank = rank
            break
    for cand in res.candidates:
        ch = cand.chunk
        if not _relevant(q, key_of(ch.video_id), ch.start_s, ch.end_s):
            continue
        if cand.dense_rank and (case.dense_rank is None or cand.dense_rank < case.dense_rank):
            case.dense_rank = cand.dense_rank
        if cand.keyword_rank and (case.keyword_rank is None
                                  or cand.keyword_rank < case.keyword_rank):
            case.keyword_rank = cand.keyword_rank
    r = case.first_relevant_rank
    case.hit1 = float(r == 1)
    case.hit3 = float(r is not None and r <= 3)
    case.mrr = 1.0 / r if r else 0.0

    covered = sum(1 for e in q.evidence if any(
        key_of(b.video_id) == e.video and overlaps(b.start, b.end, e.start, e.end)
        for b in res.evidence))
    case.context_recall = covered / len(q.evidence)
    present = {key_of(b.video_id) for b in res.evidence}
    expected = set(q.videos) or {e.video for e in q.evidence}
    case.video_recall = len(expected & present) / len(expected)
    rel_blocks = sum(1 for b in res.evidence if _relevant(q, key_of(b.video_id), b.start, b.end))
    case.precision = rel_blocks / len(res.evidence) if res.evidence else 0.0
    return case


def run_retrieval(c: Container, ds: Dataset, loaded: LoadedCorpus) -> list[RetrievalCase]:
    out = []
    with c.session_factory() as db:
        for q in ds.questions:
            res = c.retriever.retrieve(db, loaded.persona_id, q.search_query)
            out.append(score_case(q, res, loaded))
    return out


METRICS = ("hit1", "hit3", "mrr", "context_recall", "video_recall", "precision")


def summarize(cases: list[RetrievalCase]) -> dict:
    ans = [c for c in cases if c.answerable]
    out = {m: round(mean(getattr(c, m) for c in ans), 3) if ans else 0.0 for m in METRICS}
    out["tokens"] = round(mean(c.tokens for c in cases)) if cases else 0
    out["n"] = len(ans)
    return out


def by_category(cases: list[RetrievalCase]) -> dict[str, dict]:
    groups: dict[str, list[RetrievalCase]] = defaultdict(list)
    for c in cases:
        if c.answerable:
            groups[c.category].append(c)
    return {k: summarize(v) for k, v in sorted(groups.items())}


@dataclass
class GateRow:
    threshold: float
    abstain_caught: int      # abstain questions the gate would stop before calling Claude
    answerable_blocked: int  # answerable questions it would wrongly stop
    rule: str


def calibrate_gate(cases: list[RetrievalCase]) -> dict:
    """The evidence gate skips the Claude call when retrieval is clearly empty. Compare
    the production rule (weak dense AND no keyword hit) with dense-only, over thresholds."""
    must_abstain = [c for c in cases if c.expect_abstain is True]
    answerable = [c for c in cases if c.answerable]
    thresholds = sorted({round(c.best_dense, 3) for c in cases} | {0.0})

    def evaluate(t: float, use_keyword: bool) -> GateRow:
        def closed(c: RetrievalCase) -> bool:
            return c.best_dense < t and (not use_keyword or not c.keyword_hit)
        return GateRow(t, sum(closed(c) for c in must_abstain),
                       sum(closed(c) for c in answerable),
                       "dense+keyword" if use_keyword else "dense only")

    # with keyword search off (dense mode) both rules are the same; report it as dense only
    rules = (True, False) if any(c.keyword_hit for c in cases) else (False,)
    rows = [evaluate(t, kw) for kw in rules for t in thresholds]
    safe = [r for r in rows if r.answerable_blocked == 0]
    best = max(safe, key=lambda r: (r.abstain_caught, -r.threshold)) if safe else None
    ans_scores = sorted(c.best_dense for c in answerable)
    abs_scores = sorted(c.best_dense for c in must_abstain)
    return {
        "best": asdict(best) if best else None,
        "answerable_min_dense": ans_scores[0] if ans_scores else None,
        "abstain_max_dense": abs_scores[-1] if abs_scores else None,
        "abstain_with_keyword_hit": sum(c.keyword_hit for c in must_abstain),
        "abstain_total": len(must_abstain),
        "separable": bool(ans_scores and abs_scores and abs_scores[-1] < ans_scores[0]),
    }
