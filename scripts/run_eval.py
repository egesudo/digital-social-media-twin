"""Phase 5 evaluation runner.

    retrieval   free, no API keys: retrieval metrics for the production configuration,
                or the whole experiment grid with --grid
    e2e         real chat turns with Claude, under a hard spending cap that persists in
                data/eval/spend.json (default cap $5 in total, across runs)

    .venv\\Scripts\\python scripts\\run_eval.py retrieval --grid
    .venv\\Scripts\\python scripts\\run_eval.py e2e --limit 5          (a cheap first look)
    .venv\\Scripts\\python scripts\\run_eval.py e2e --judge --budget 5

Reports are written to eval/reports/. Use --dataset to evaluate another dataset folder
(same layout: corpus/*.txt + questions.json), e.g. one exported with build_eval_set.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.evaluation.dataset import load_dataset  # noqa: E402
from app.evaluation.e2e_eval import Budget, cases_to_json, run_e2e, summarize_e2e  # noqa: E402
from app.evaluation.experiments import GRID, ExperimentRunner  # noqa: E402
from app.evaluation.harness import load_corpus  # noqa: E402
from app.evaluation.report import e2e_report, retrieval_report  # noqa: E402


def cmd_retrieval(args, ds) -> int:
    runner = ExperimentRunner(ds, ROOT / "data")
    grid = GRID if args.grid else GRID[:1]
    results = []
    for name, overrides in grid:
        r = runner.run(name, overrides)
        s = r.summary
        print(f"{name:32s} recall {s['context_recall']:.3f}  hit@1 {s['hit1']:.3f}  "
              f"MRR {s['mrr']:.3f}  tokens {s['tokens']}", flush=True)
        results.append(r)
    out = args.out / f"retrieval-{ds.name}-{date.today():%Y%m%d}.md"
    out.write_text(retrieval_report(ds, results, f"Retrieval evaluation: {ds.name}"),
                   encoding="utf-8")
    print(f"\nReport: {out.relative_to(ROOT)}")
    return 0


def cmd_e2e(args, ds) -> int:
    settings_probe = Settings()  # reads .env for ANTHROPIC_API_KEY like the app does
    if not settings_probe.anthropic_api_key:
        print("ANTHROPIC_API_KEY is not set (.env or environment); e2e needs Claude.")
        return 2
    budget = Budget(ROOT / "data" / "eval" / "spend.json", args.budget)
    print(f"Budget: ${budget.spent:.3f} of ${budget.cap:.2f} already spent; "
          f"${budget.remaining:.3f} left.")
    if budget.remaining <= 0:
        return 1
    only = set(args.only.split(",")) if args.only else None
    with tempfile.TemporaryDirectory(prefix="dst-e2e-") as tmp:
        s = Settings(database_url=f"sqlite:///{Path(tmp, 'e2e.db').as_posix()}",
                     start_worker=False, sync_enabled=False, classify_enabled=False)
        c = build_container(s)
        try:
            loaded = load_corpus(c, ds)

            def progress(n, total, case):
                status = case.failure or case.error or "ok"
                print(f"  [{n}/{total}] {case.qid:4s} {status:22s} ${case.cost_usd:.4f}",
                      flush=True)

            run = run_e2e(c, ds, loaded, budget, judge=args.judge, only=only,
                          limit=args.limit, progress=progress)
        finally:
            c.engine.dispose()
    summary = summarize_e2e(run.cases)
    stamp = f"{ds.name}-{date.today():%Y%m%d}"
    config = {"retrieval_mode": s.retrieval_mode, "retrieval_top_k": s.retrieval_top_k}
    (args.out / f"e2e-{stamp}.md").write_text(
        e2e_report(ds, run, config, f"End-to-end evaluation: {ds.name}"), encoding="utf-8")
    (args.out / f"e2e-{stamp}.json").write_text(json.dumps(
        {"summary": summary, "config": config, "stopped": run.stopped,
         "cases": cases_to_json(run.cases)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print(f"\nSpent ${run.spent_usd:.4f} this run; ${budget.spent:.4f} of ${budget.cap:.2f} "
          f"in total. Report: eval/reports/e2e-{stamp}.md")
    return 0 if not run.stopped else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", type=Path, default=ROOT / "eval")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "reports")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("retrieval", help="free retrieval metrics")
    r.add_argument("--grid", action="store_true", help="run every experiment configuration")
    e = sub.add_parser("e2e", help="end-to-end with Claude (costs money)")
    e.add_argument("--budget", type=float, default=5.0, help="total cap in USD across runs")
    e.add_argument("--limit", type=int, default=None, help="first N questions only")
    e.add_argument("--only", default=None, help="comma-separated question ids")
    e.add_argument("--judge", action="store_true", help="add a Claude Haiku faithfulness judge")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    ds = load_dataset(args.dataset)
    return cmd_retrieval(args, ds) if args.cmd == "retrieval" else cmd_e2e(args, ds)


if __name__ == "__main__":
    raise SystemExit(main())
