"""Build an evaluation set from a persona you already ingested (real channel).

    .venv\\Scripts\\python scripts\\build_eval_set.py --list
    .venv\\Scripts\\python scripts\\build_eval_set.py PERSONA_ID --name mychannel
    .venv\\Scripts\\python scripts\\build_eval_set.py PERSONA_ID --name mychannel --draft 2

Writes data/eval/<name>/corpus/*.txt (real caption timing) and, with --draft N, a
questions.json with N model-drafted questions per video (the engine chosen on the Setup page;
up to --max-videos videos)
plus generic must-abstain questions. Drafts are only kept when their evidence phrase is
found verbatim, but YOU must review them before trusting any number. Then:

    .venv\\Scripts\\python scripts\\run_eval.py --dataset data\\eval\\mychannel retrieval --grid

data/ is git-ignored on purpose: real transcripts belong to their creators.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.db.models import Persona, Video, VideoStatus  # noqa: E402
from app.errors import AppError  # noqa: E402
from app.evaluation.build import (  # noqa: E402
    draft_questions,
    export_persona,
    load_exported,
    write_questions,
)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("persona_id", nargs="?")
    ap.add_argument("--list", action="store_true", help="list personas and indexed videos")
    ap.add_argument("--name", default=None, help="dataset folder name under data/eval/")
    ap.add_argument("--draft", type=int, default=0, help="model-drafted questions per video "
                    "(uses the chosen engine: ollama is free, claude is paid)")
    ap.add_argument("--max-videos", type=int, default=20)
    args = ap.parse_args()

    settings = get_settings()
    c = build_container(settings)
    with c.session_factory() as db:
        if args.list or not args.persona_id:
            rows = db.execute(select(Persona.id, Persona.name, func.count(Video.id))
                              .join(Video, (Video.persona_id == Persona.id)
                                    & (Video.status == VideoStatus.INDEXED), isouter=True)
                              .group_by(Persona.id)).all()
            for pid, name, n in rows:
                print(f"{pid}  {n:4d} indexed  {name}")
            return 0
        out = ROOT / "data" / "eval" / (args.name or args.persona_id)
        files = export_persona(db, args.persona_id, out)
    print(f"Exported {len(files)} video(s) to {out.relative_to(ROOT)}/corpus")
    if not args.draft:
        print("No questions drafted (use --draft N); write questions.json by hand.")
        return 0
    if not c.llm.configured:
        print("No model is enabled (LLM_PROVIDER=none), so questions cannot be drafted. "
              "Choose the free local model (ollama) on the Setup page, or write "
              "questions.json by hand.")
        return 2

    drafted, cost = [], 0.0
    for video in load_exported(out)[:args.max_videos]:
        try:
            qs, usd = draft_questions(c.llm, settings.llm_classify_model, video,
                                      per_video=args.draft)
        except AppError as exc:
            print(f"  {video.key}: {exc.code.value}")
            continue
        drafted += qs
        cost += usd
        print(f"  {video.key}: {len(qs)} question(s) kept")
    path = write_questions(out, drafted)
    print(f"\n{len(drafted)} drafted question(s) → {path.relative_to(ROOT)} (cost ${cost:.4f}).")
    print("Review each one (question, evidence, must_mention) before running the eval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
