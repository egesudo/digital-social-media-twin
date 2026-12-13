"""Phase 5 evaluation module: dataset, retrieval metrics, gate calibration, budget, e2e."""

import json
import re
from pathlib import Path

import pytest

from app.errors import AppError, ErrorCode
from app.evaluation.dataset import DatasetError, load_dataset, parse_corpus_file
from app.evaluation.e2e_eval import Budget, run_e2e, summarize_e2e
from app.evaluation.harness import load_corpus
from app.evaluation.report import e2e_report, retrieval_report
from app.evaluation.retrieval_eval import (
    RetrievalCase,
    calibrate_gate,
    run_retrieval,
    summarize,
)

REPO_EVAL = Path(__file__).resolve().parents[2] / "eval"

BIKE = """id: EvalBike001
title: Bisiklet turu
language: tr
published: 2024-09-22
captions: auto
description: Tur.

İstanbul'dan İzmir'e bisikletle altı yüz yirmi kilometre sürdüm. Yolda iki kez lastiğim patladı.

En güzel kısım Ayvalık'tı. Bir sonraki hedefim Kapadokya.
"""

COFFEE = """id: EvalCoff001
title: Coffee habits
language: en
published: 2025-01-05
captions: manual
description: Coffee.

I drink my first coffee ninety minutes after waking up. After two in the afternoon I switch to green tea.
"""

QUESTIONS = {"questions": [
    {"id": "q1", "category": "factual", "lang": "tr", "question": "Bisikletle kaç kilometre sürdün?",
     "expect": {"abstain": False, "videos": ["v01"],
                "evidence": [["v01", "altı yüz yirmi kilometre sürdüm"]],
                "must_mention": [["altı yüz yirmi", "620"]]}},
    {"id": "q2", "category": "factual", "lang": "en", "question": "When do you drink your first coffee?",
     "expect": {"abstain": False, "videos": ["v02"],
                "evidence": [["v02", "ninety minutes after waking up"]],
                "must_mention": [["ninety", "90"]], "must_not_mention": ["espresso"]}},
    {"id": "a1", "category": "abstain", "lang": "en", "question": "What is your favourite football team?",
     "expect": {"abstain": True}},
]}


def _write_dataset(root: Path, questions=None) -> Path:
    (root / "corpus").mkdir(parents=True)
    (root / "corpus" / "v01-bike.txt").write_text(BIKE, encoding="utf-8")
    (root / "corpus" / "v02-coffee.txt").write_text(COFFEE, encoding="utf-8")
    (root / "questions.json").write_text(json.dumps(questions or QUESTIONS), encoding="utf-8")
    return root


def _first_block(req):
    content = req.messages[-1]["content"]
    m = re.search(r"\[S1\][^\n]*\n(.+?)(?:\n\n|\n</evidence>)", content, re.S)
    return m.group(1).strip()


def _answer(req):
    if req.purpose != "answer":
        return {"query": "x"}
    if "football" in req.messages[-1]["content"]:
        return {"answer_language": "en", "abstain": True, "claims": [], "followups": []}
    text = _first_block(req)
    lang = "tr" if "Bisiklet" in req.messages[-1]["content"].split("Question:")[-1] else "en"
    quote = " ".join(text.split()[:6])
    return {"answer_language": lang, "abstain": False, "followups": [],
            "claims": [{"type": "direct", "text": text, "source_ids": ["S1"], "quote": quote}]}


# ---- dataset ---------------------------------------------------------------------------------
def test_auto_captions_are_lowercased_unpunctuated_and_timed(tmp_path):
    root = _write_dataset(tmp_path / "ds")
    v = parse_corpus_file(root / "corpus" / "v01-bike.txt")
    assert v.key == "v01" and v.captions == "auto" and v.raw_transcript().is_generated
    assert v.segments[0].text.startswith("istanbul'dan izmir'e")  # Turkish İ → i, no dot
    assert all("." not in s.text for s in v.segments)
    starts = [s.start for s in v.segments]
    assert starts == sorted(starts) and starts[0] == 0.5
    span = v.locate("Ayvalık'tı")  # case/punctuation-insensitive
    assert span and span[0] > v.segments[0].start and span[1] > span[0]


def test_missing_evidence_phrase_is_a_dataset_error(tmp_path):
    bad = {"questions": [{"id": "x", "question": "?", "expect": {
        "abstain": False, "evidence": [["v01", "this sentence is not in the video"]]}}]}
    with pytest.raises(DatasetError, match="phrase not found"):
        load_dataset(_write_dataset(tmp_path / "ds", bad))


def test_committed_eval_set_is_consistent():
    ds = load_dataset(REPO_EVAL)
    assert len(ds.videos) == 16 and len(ds.questions) >= 40
    assert {v.language for v in ds.videos.values()} == {"tr", "en"}
    for q in ds.questions:
        for e in q.evidence:  # each gold phrase occurs exactly once → unambiguous timestamps
            assert ds.videos[e.video].count(e.phrase) == 1, (q.id, e.phrase)
        if q.history:
            assert q.standalone, q.id
    assert sum(q.expect_abstain is True for q in ds.questions) >= 8


# ---- retrieval metrics -----------------------------------------------------------------------
def test_retrieval_metrics_on_a_real_index(make_client, tmp_path):
    ds = load_dataset(_write_dataset(tmp_path / "ds"))
    c = make_client().container
    loaded = load_corpus(c, ds)
    assert loaded.chunks >= 2 and set(loaded.video_db_ids) == {"v01", "v02"}
    cases = {x.qid: x for x in run_retrieval(c, ds, loaded)}
    assert cases["q1"].hit1 == 1.0 and cases["q1"].context_recall == 1.0
    assert cases["q2"].first_relevant_rank == 1 and cases["q2"].video_recall == 1.0
    assert cases["a1"].answerable is False and cases["a1"].context_recall == 0.0
    s = summarize(list(cases.values()))
    assert s["n"] == 2 and s["context_recall"] == 1.0


def test_gate_calibration_never_blocks_answerable_questions():
    def case(qid, dense, kw, answerable):
        return RetrievalCase(qid, "x", answerable, None if answerable else True, dense, kw)
    cases = [case("a", 0.82, False, True), case("b", 0.85, True, True),
             case("c", 0.70, False, False), case("d", 0.74, True, False),
             case("e", 0.83, False, False)]
    g = calibrate_gate(cases)
    assert g["best"]["answerable_blocked"] == 0 and g["best"]["threshold"] <= 0.82
    assert g["best"]["abstain_caught"] == 2 and g["best"]["rule"] == "dense only"
    assert g["separable"] is False  # 0.83 (unanswerable) > 0.82 (answerable)


# ---- budget ----------------------------------------------------------------------------------
def test_budget_ledger_persists_and_enforces_the_cap(tmp_path):
    path = tmp_path / "spend.json"
    b = Budget(path, cap_usd=1.0)
    b.check(0.5)
    b.add(0.75)
    again = Budget(path, cap_usd=1.0)
    assert again.spent == 0.75 and again.remaining == 0.25
    with pytest.raises(Exception, match="already spent"):
        again.check(0.3)


# ---- end to end (fake Claude) ----------------------------------------------------------------
def _e2e_setup(make_client, fake_llm, tmp_path):
    ds = load_dataset(_write_dataset(tmp_path / "ds"))
    fake_llm.handler = _answer
    c = make_client().container
    return ds, c, load_corpus(c, ds)


def test_e2e_scores_answers_citations_and_abstention(make_client, fake_llm, tmp_path):
    ds, c, loaded = _e2e_setup(make_client, fake_llm, tmp_path)
    budget = Budget(tmp_path / "spend.json", 1.0)
    run = run_e2e(c, ds, loaded, budget)
    cases = {x.qid: x for x in run.cases}
    assert run.stopped is None and len(cases) == 3
    q1 = cases["q1"]
    assert q1.failure is None and not q1.abstained and q1.mention == 1.0
    assert q1.cited_right_video == 1.0 and q1.cited_gold_span == 1.0
    assert q1.quotes == q1.quotes_verified == 1 and q1.language_ok
    assert cases["a1"].abstained and cases["a1"].abstain_ok and cases["a1"].no_persona_claims
    s = summarize_e2e(run.cases)
    assert s["answered_when_answerable"] == 1.0 and s["abstained_when_unanswerable"] == 1.0
    assert s["passed"] == 3 and s["cost_usd"] > 0
    assert budget.spent == pytest.approx(run.spent_usd) and budget.data["runs"][0]["questions"] == 3
    report = e2e_report(ds, run, {"retrieval_mode": "dense", "retrieval_top_k": 6}, "E2E")
    assert "Abstained when they don't (strict)" in report and "| q1 |" in report


def test_e2e_attributes_a_wrong_answer_to_generation(make_client, fake_llm, tmp_path):
    ds, c, loaded = _e2e_setup(make_client, fake_llm, tmp_path)
    fake_llm.handler = lambda req: {"answer_language": "en", "abstain": True, "claims": [],
                                    "followups": []}
    run = run_e2e(c, ds, loaded, Budget(tmp_path / "s.json", 1.0), only={"q2"})
    (case,) = run.cases
    # the evidence reached the prompt, Claude still abstained → a generation failure
    assert case.abstained and case.context_recall == 1.0 and case.failure == "generation"


def test_e2e_stops_before_exceeding_the_budget(make_client, fake_llm, tmp_path):
    ds, c, loaded = _e2e_setup(make_client, fake_llm, tmp_path)
    run = run_e2e(c, ds, loaded, Budget(tmp_path / "s.json", 0.10))
    assert run.cases == [] and run.stopped.startswith("budget")
    assert fake_llm.answer_requests() == []


def test_e2e_stops_on_an_auth_error(make_client, fake_llm, tmp_path):
    ds, c, loaded = _e2e_setup(make_client, fake_llm, tmp_path)
    fake_llm.raise_next = AppError(ErrorCode.LLM_AUTH, "bad key")
    run = run_e2e(c, ds, loaded, Budget(tmp_path / "s.json", 1.0))
    assert len(run.cases) == 1 and run.cases[0].error.startswith("LLM_AUTH")
    assert run.stopped.startswith("LLM_AUTH")


def test_retrieval_report_renders(make_client, tmp_path):
    from app.evaluation.experiments import RunResult
    ds = load_dataset(_write_dataset(tmp_path / "ds"))
    c = make_client().container
    cases = run_retrieval(c, ds, load_corpus(c, ds))
    r = RunResult("prod", {}, 2, 0.1, summarize(cases), {}, calibrate_gate(cases), cases)
    md = retrieval_report(ds, [r], "Retrieval")
    assert "| prod | 2 |" in md and "Evidence gate calibration" in md


# ---- building a set from an ingested persona --------------------------------------------------
def test_export_keeps_real_timing_and_round_trips(make_client, tmp_path):
    from app.evaluation.build import export_persona, load_exported, write_questions
    ds = load_dataset(_write_dataset(tmp_path / "ds"))
    c = make_client().container
    loaded = load_corpus(c, ds)
    out = tmp_path / "exported"
    with c.session_factory() as db:
        files = export_persona(db, loaded.persona_id, out)
    assert len(files) == 2
    assert re.search(r"^\[\d+\.\d{2}\+\d+\.\d{2}\] ", files[0].read_text(encoding="utf-8"), re.M)
    videos = {v.video_id: v for v in load_exported(out)}
    coffee = videos["EvalCoff001"]
    assert coffee.language == "en" and coffee.captions == "manual"
    assert coffee.locate("ninety minutes after waking up") is not None
    # timing comes from the file, not from the synthetic speaking-rate model
    with c.session_factory() as db:
        from app.db.models import Transcript, Video
        v = db.get(Video, loaded.video_db_ids["v02"])
        stored = db.query(Transcript).filter_by(video_id=v.id).one().segments
    assert [round(s.start, 2) for s in coffee.segments] == [round(s.start_s, 2) for s in stored]
    write_questions(out, [])
    reloaded = load_dataset(out)  # exported folder + questions.json is a valid dataset
    assert len(reloaded.videos) == 2 and all(q.expect_abstain for q in reloaded.questions)


def test_drafts_without_a_verbatim_evidence_phrase_are_dropped(fake_llm, tmp_path):
    from app.evaluation.build import draft_questions
    video = parse_corpus_file(_write_dataset(tmp_path / "ds") / "corpus" / "v02-coffee.txt")
    fake_llm.handler = lambda req: {"questions": [
        {"question": "When is your first coffee?",
         "evidence_phrase": "first coffee ninety minutes after waking", "keywords": ["ninety"]},
        {"question": "Invented?", "evidence_phrase": "I never drink coffee at all",
         "keywords": []}]}
    drafted, cost = draft_questions(fake_llm, "claude-haiku-5-5", video, per_video=2)
    assert [d["question"] for d in drafted] == ["When is your first coffee?"]
    assert drafted[0]["review"] == "unchecked" and drafted[0]["expect"]["videos"] == ["v02"]
    assert drafted[0]["expect"]["must_mention"] == [["ninety"]] and cost >= 0
    assert fake_llm.requests[0].purpose == "eval_draft"
