"""Diagnostic: can THIS machine fetch YouTube transcripts? (Phase 2 exit check)

Uses exactly the same code path as the app (URL parser → provider → pipeline), without
touching the database.

    .venv\\Scripts\\python scripts\\check_youtube.py https://www.youtube.com/watch?v=VIDEO_ID
    .venv\\Scripts\\python scripts\\check_youtube.py https://www.youtube.com/@handle   (needs YOUTUBE_API_KEY)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import get_settings  # noqa: E402
from app.errors import AppError  # noqa: E402
from app.ingestion.pipeline import process  # noqa: E402
from app.ingestion.providers.youtube_data_api import YouTubeDataApiClient  # noqa: E402
from app.ingestion.providers.youtube_transcript import YouTubeTranscriptApiProvider  # noqa: E402
from app.ingestion.urls import parse_youtube_url  # noqa: E402


def fmt_time(sec: float) -> str:
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def check_video(video_id: str, languages: list[str]) -> int:
    print(f"\n▶ Transcript for {video_id} (languages: {languages})")
    try:
        raw = YouTubeTranscriptApiProvider().fetch(video_id, languages)
    except AppError as exc:
        print(f"  ✗ {exc.code}: {exc.message}")
        if exc.code == "BLOCKED":
            print("    YouTube is blocking this network. Wait a while or try another network.")
        return 1
    tracks = ", ".join(f"{t.language_code}{' (auto)' if t.is_generated else ''}"
                       for t in raw.available_tracks)
    print(f"  ✓ available tracks: {tracks}")
    print(f"  ✓ chosen: {raw.language_code} ({'auto-generated' if raw.is_generated else 'manual'})"
          f", {len(raw.segments)} raw snippets")
    p = process(raw)
    print(f"  ✓ after processing: {p.stats}")
    print(f"  ✓ detected language: {p.detected_language}")
    for s in p.segments[:6]:
        print(f"    [{fmt_time(s.start)}–{fmt_time(s.end)}] {s.text}")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Turkish characters on Windows consoles
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url")
    ap.add_argument("--languages", default=None, help="e.g. tr,en (default from .env)")
    ap.add_argument("--max-videos", type=int, default=3)
    args = ap.parse_args()

    settings = get_settings()
    languages = args.languages.split(",") if args.languages else settings.language_list
    try:
        ref = parse_youtube_url(args.url)
    except AppError as exc:
        print(f"✗ {exc.code}: {exc.message}")
        return 2

    if ref.kind == "video":
        return check_video(ref.video_id, languages)

    key = settings.youtube_api_key.get_secret_value() if settings.youtube_api_key else None
    print(f"▶ Channel {ref.canonical_url} via YouTube Data API v3")
    try:
        channel, videos = YouTubeDataApiClient(key).list_channel_videos(ref, args.max_videos)
    except AppError as exc:
        print(f"  ✗ {exc.code}: {exc.message}")
        return 1
    print(f"  ✓ {channel.title} ({channel.channel_id}), uploads={channel.uploads_playlist_id}")
    for v in videos:
        print(f"    {v.video_id}  {v.published_at:%Y-%m-%d}  {v.duration_s}s  {v.title}")
    return check_video(videos[0].video_id, languages) if videos else 0


if __name__ == "__main__":
    raise SystemExit(main())
