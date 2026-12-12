"""End-to-end channel check: the same steps the UI triggers, run synchronously.

channel link → Data API video list → transcripts (worker) → chunks + embeddings → topic labels

Used by scripts/check_channel.py on the user's machine (YouTube refuses transcript requests
from most data-centre IPs, so a real run belongs there) and by tests with fakes. It works on
whatever database the container was built with: the script gives it a throwaway one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select

from .container import Container
from .db.models import Chunk, IngestionJob, JobStatus, LLMCall, Persona, Video, VideoStatus
from .errors import AppError
from .ingestion.service import primary_transcript


@dataclass
class VideoCheck:
    youtube_id: str
    title: str
    status: str
    error: str | None = None
    language: str | None = None
    auto_generated: bool | None = None
    segments: int = 0
    chunks: int = 0
    topics: list[str] = field(default_factory=list)
    summary: str | None = None


@dataclass
class ChannelCheckReport:
    url: str
    channel_title: str | None = None
    listed: int = 0
    videos: list[VideoCheck] = field(default_factory=list)
    error: str | None = None             # a step that stopped the whole check
    job_stopped: str | None = None       # e.g. "BLOCKED: …": later videos were not tried
    classify_skipped: str | None = None  # why topic labelling did not run
    classify_stopped: str | None = None  # error code that ended labelling early
    llm_cost_usd: float = 0.0

    @property
    def fetched(self) -> int:
        return sum(1 for v in self.videos if v.segments)

    @property
    def indexed(self) -> int:
        return sum(1 for v in self.videos if v.status == VideoStatus.INDEXED)

    @property
    def labelled(self) -> int:
        return sum(1 for v in self.videos if v.topics)

    @property
    def ok(self) -> bool:
        """Every step that could run produced something: at least one transcript stored and
        indexed, and labels for every indexed video unless labelling was skipped."""
        if self.error or not self.fetched or not self.indexed:
            return False
        return self.classify_skipped is not None or self.labelled == self.indexed


def run_channel_check(c: Container, url: str, *, max_videos: int = 5,
                      persona_name: str = "Channel check", classify: bool = True
                      ) -> ChannelCheckReport:
    report = ChannelCheckReport(url=url)
    with c.session_factory() as db:
        persona = Persona(name=persona_name,
                          languages=",".join(c.settings.language_list) or "tr,en")
        db.add(persona)
        db.commit()
        pid = persona.id

        try:
            added = c.ingestion.add_url_source(db, persona, url, max_videos)
        except AppError as exc:
            report.error = f"{exc.code.value}: {exc.message}"
            return report
        report.channel_title = added.source.title
        report.listed = len(added.added) + len(added.already_present)
        if not report.listed:
            report.error = "The channel has no public uploads"
            return report
        job = c.ingestion.create_ingest_job(db, persona, None)
        job_id = job.id

    c.worker.run_job(job_id)  # synchronous: same code the background worker runs

    with c.session_factory() as db:
        job = db.get(IngestionJob, job_id)
        if job.status == JobStatus.STOPPED:
            report.job_stopped = job.error
        if not classify:
            report.classify_skipped = "turned off (--no-classify)"
        elif not c.classifier.enabled:
            report.classify_skipped = ("ANTHROPIC_API_KEY is not set" if not c.llm.configured
                                       else "CLASSIFY_ENABLED=false")
        else:
            outcome = c.classifier.run_pending(db, limit=max_videos)
            report.classify_stopped = outcome.stopped

        videos = db.scalars(select(Video).where(Video.persona_id == pid)
                            .order_by(Video.published_at.desc().nulls_last())).all()
        for v in videos:
            t = primary_transcript(v)
            report.videos.append(VideoCheck(
                youtube_id=v.youtube_video_id or "", title=v.title, status=v.status,
                error=f"{v.error_code}: {v.error_detail}" if v.error_code else None,
                language=t.language_code if t else None,
                auto_generated=t.is_generated if t else None,
                segments=len(t.segments) if t else 0,
                chunks=db.scalar(select(func.count()).select_from(Chunk)
                                 .where(Chunk.video_id == v.id)) or 0,
                topics=v.topics, summary=v.summary))
        report.llm_cost_usd = float(db.scalar(
            select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0))
            .where(LLMCall.persona_id == pid)) or 0.0)
    return report
