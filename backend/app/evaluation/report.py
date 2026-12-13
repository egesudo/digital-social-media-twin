"""Markdown reports for retrieval experiments and end-to-end runs."""

from __future__ import annotations

from .dataset import Dataset
from .e2e_eval import E2ERun, summarize_e2e
from .experiments import RunResult
from .retrieval_eval import METRICS

LABELS = {"hit1": "hit@1", "hit3": "hit@3", "mrr": "MRR", "context_recall": "context recall",
          "video_recall": "video recall", "precision": "precision"}


def _fmt(v) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v)


def _table(header: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(_fmt(x) for x in r) + " |" for r in rows]
    return out


def dataset_line(ds: Dataset) -> str:
    langs = sorted({v.language for v in ds.videos.values()})
    by_lang = ", ".join(f"{sum(v.language == lang for v in ds.videos.values())} {lang}"
                        for lang in langs)
    answerable = sum(q.answerable for q in ds.questions)
    abstain = sum(q.expect_abstain is True for q in ds.questions)
    return (f"Dataset `{ds.name}`: {len(ds.videos)} videos ({by_lang}), "
            f"{len(ds.questions)} questions ({answerable} with gold evidence, "
            f"{abstain} that must abstain).")


def retrieval_report(ds: Dataset, results: list[RunResult], title: str) -> str:
    lines = [f"# {title}", "", dataset_line(ds), "",
             "Metrics are over questions with gold evidence. Context recall is the share of "
             "gold evidence spans that reach Claude's prompt; tokens is the mean context size.",
             ""]
    header = ["configuration", "chunks", *(LABELS[m] for m in METRICS), "tokens"]
    rows = [[r.name, r.chunks, *(r.summary[m] for m in METRICS), r.summary["tokens"]]
            for r in results]
    lines += _table(header, rows)

    first = results[0]
    cats = sorted({k for r in results for k in r.categories})
    lines += ["", "## Context recall by question type", ""]
    lines += _table(["configuration", *cats],
                    [[r.name, *(r.categories.get(k, {}).get("context_recall") for k in cats)]
                     for r in results])

    lines += ["", f"## Evidence gate calibration ({first.name})", ""]
    g = first.gate
    lines.append(f"- lowest top score of an answerable question: {_fmt(g['answerable_min_dense'])}")
    lines.append(f"- highest top score of an unanswerable question: {_fmt(g['abstain_max_dense'])}")
    lines.append(f"- unanswerable questions with a keyword hit: "
                 f"{g['abstain_with_keyword_hit']}/{g['abstain_total']}")
    if g["best"]:
        b = g["best"]
        lines.append(f"- best threshold that blocks no answerable question: {b['threshold']} "
                     f"({b['rule']}), stops {b['abstain_caught']}/{g['abstain_total']} "
                     "unanswerable questions before calling Claude")
    lines.append(f"- scores separable: {'yes' if g['separable'] else 'no'}")

    lines += ["", f"## Misses ({first.name})", ""]
    misses = [c for c in first.cases if c.answerable and c.context_recall < 1]
    if not misses:
        lines.append("None: every gold span reached the prompt.")
    else:
        lines += _table(["question", "type", "context recall", "first relevant rank",
                         "dense rank", "keyword rank", "blocks sent"],
                        [[c.qid, c.category, c.context_recall, c.first_relevant_rank,
                          c.dense_rank, c.keyword_rank, ", ".join(c.retrieved)]
                         for c in misses])
    return "\n".join(lines) + "\n"


E2E_ROWS = [
    ("answered_when_answerable", "Answered when the videos cover it"),
    ("abstained_when_unanswerable", "Abstained when they don't (strict)"),
    ("no_persona_claims_when_unanswerable", "Nothing attributed to the creator when they don't"),
    ("must_mention", "Key facts present (must-mention)"),
    ("cited_right_video", "Citations point to an expected video"),
    ("cited_gold_span", "Citations overlap the gold timestamp"),
    ("quote_verified", "Direct quotes verified verbatim"),
    ("language_match", "Answer in the question's language"),
    ("judge_supported", "Claims supported by cited excerpts (Haiku judge)"),
]


def e2e_report(ds: Dataset, run: E2ERun, config: dict, title: str) -> str:
    s = summarize_e2e(run.cases)
    lines = [f"# {title}", "", dataset_line(ds), "",
             f"Run {run.started}, answer model `{run.model}`, retrieval "
             f"`{config.get('retrieval_mode')}`, top_k {config.get('retrieval_top_k')}.",
             f"Questions run: {s['questions']} ({s['errors']} errors), passed {s['passed']}."]
    if run.stopped:
        lines.append(f"**Stopped early:** {run.stopped}")
    lines += ["", *_table(["metric", "value"], [[label, s[k]] for k, label in E2E_ROWS]), ""]
    lines += [f"Cost ${s['cost_usd']} (${s['cost_per_question']} per question), "
              f"latency p50 {s['latency_p50_ms']} ms / p95 {s['latency_p95_ms']} ms, "
              f"{s['input_tokens']} input + {s['output_tokens']} output tokens.", ""]
    if s["failures"]:
        lines += ["## Failures by cause", "",
                  *_table(["cause", "count"], sorted(s["failures"].items())), ""]
    lines += ["## Per question", ""]
    lines += _table(
        ["q", "type", "abstained", "claims d/i/g/e", "mention", "right video", "gold span",
         "quotes ok", "cost $", "failure"],
        [[c.qid, c.category, c.abstained, f"{c.direct}/{c.interpretation}/{c.general}/{c.excerpt}",
          c.mention, c.cited_right_video, c.cited_gold_span,
          f"{c.quotes_verified}/{c.quotes}", round(c.cost_usd, 4), c.failure or c.error or ""]
         for c in run.cases])
    return "\n".join(lines) + "\n"
