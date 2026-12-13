"""End-to-end check: does a channel link produce transcripts AND topic labels on THIS machine?

Runs the app's own pipeline (Data API listing → transcript fetch → chunks + embeddings →
topic labels) on a throwaway database, then prints what each step produced.
Your real data/app.db is not touched; downloaded models in data/models are reused.

    .venv\\Scripts\\python scripts\\check_channel.py https://www.youtube.com/@handle
    .venv\\Scripts\\python scripts\\check_channel.py https://www.youtube.com/@handle --max-videos 3

Needs YOUTUBE_API_KEY (channel listing). Topic labels are free keywords by default
(LLM_PROVIDER=none); with LLM_PROVIDER=ollama the local model labels them, and only with
LLM_PROVIDER=claude does labelling cost money (5 videos with Haiku 5.5: well under one cent).
Exit code 0 = every step worked, 1 = a step failed, 2 = bad arguments.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings  # noqa: E402
from app.container import build_container  # noqa: E402
from app.diagnostics import ChannelCheckReport, run_channel_check  # noqa: E402

HINTS = {
    "BLOCKED": "YouTube is refusing this network (common on cloud/VPN IPs). Try your home "
               "connection, or wait an hour and run again.",
    "API_KEY_MISSING": "Set YOUTUBE_API_KEY in .env (README: 'YouTube Data API anahtarı').",
    "API_KEY_INVALID": "Check YOUTUBE_API_KEY and that 'YouTube Data API v3' is enabled for "
                       "its Google Cloud project.",
    "QUOTA_EXCEEDED": "The YouTube Data API daily quota is used up; it resets at midnight "
                      "Pacific time.",
    "NO_TRANSCRIPT": "That video has no captions in the persona languages (LANGUAGES in .env).",
}


def _short(text: str | None, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _hint(text: str | None) -> str:
    code = (text or "").split(":", 1)[0]
    return f"\n      → {HINTS[code]}" if code in HINTS else ""


def print_report(r: ChannelCheckReport) -> None:
    print(f"\n1. Channel link  {r.url}")
    if r.channel_title:
        print(f"   ✓ {r.channel_title}: {r.listed} newest video(s) listed")
    if r.error:
        print(f"   ✗ {_short(r.error)}{_hint(r.error)}")
        return

    print(f"\n2. Transcripts   {r.fetched}/{len(r.videos)} fetched, {r.indexed} indexed")
    for v in r.videos:
        if v.segments:
            kind = "auto" if v.auto_generated else "manual"
            print(f"   ✓ {v.youtube_id}  {v.language} ({kind}), {v.segments} segments, "
                  f"{v.chunks} chunks  {v.title[:60]}")
        elif v.error:
            print(f"   ✗ {v.youtube_id}  {v.title[:60]}\n      {_short(v.error)}{_hint(v.error)}")
        else:
            print(f"   – {v.youtube_id}  not tried  {v.title[:60]}")
    untried = sum(1 for v in r.videos if not v.segments and not v.error)
    if r.job_stopped and untried:
        code = r.job_stopped.split(":", 1)[0]
        print(f"   ✗ stopped after {code}: {untried} video(s) not tried, to avoid more refusals")

    print(f"\n3. Topic labels  {r.labelled}/{r.indexed} indexed video(s) labelled")
    if r.classify_skipped:
        print(f"   – skipped: {r.classify_skipped}")
    for v in r.videos:
        if v.topics:
            print(f"   ✓ {v.youtube_id}  {', '.join(v.topics)}")
            if v.summary:
                print(f"      {v.summary[:160]}")
    if r.classify_stopped:
        print(f"   ✗ stopped early: {r.classify_stopped}")
    if r.llm_cost_usd:
        print(f"   Claude cost for this check: ${r.llm_cost_usd:.4f}")

    print("\n" + ("✓ The channel link works end to end on this machine." if r.ok else
                  "✗ Not every step worked; see the lines marked ✗ above."))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Turkish characters on Windows consoles
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url", help="channel link, e.g. https://www.youtube.com/@handle")
    ap.add_argument("--max-videos", type=int, default=5, help="newest N videos (default 5)")
    ap.add_argument("--no-classify", action="store_true", help="skip topic labels")
    args = ap.parse_args()
    if not 1 <= args.max_videos <= 50:
        print("--max-videos must be between 1 and 50")
        return 2

    with tempfile.TemporaryDirectory(prefix="dst-check-") as tmp:
        settings = Settings(database_url=f"sqlite:///{Path(tmp, 'check.db').as_posix()}",
                            start_worker=False, sync_enabled=False)
        c = build_container(settings)
        try:
            print(f"Checking with the newest {args.max_videos} video(s); "
                  f"languages {','.join(settings.language_list)}. This can take a minute…")
            report = run_channel_check(c, args.url, max_videos=args.max_videos,
                                       classify=not args.no_classify)
        finally:
            c.engine.dispose()  # release the SQLite file so Windows can delete the temp dir
    print_report(report)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
