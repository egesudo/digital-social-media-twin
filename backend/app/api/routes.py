"""REST endpoints: personas, sources (+ re-sync), videos, transcripts, jobs, topics.

Prefix: /api/v1. Errors always look like {"error": {"code", "message", "details"}}.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import __version__
from ..container import Container
from ..db.models import Chunk, IngestionJob, Persona, Segment, Source, Transcript, Video
from ..errors import AppError, ErrorCode, NotFoundError
from ..rag import keyword_index
from ..rag.classify import persona_labels
from . import schemas as s
from .deps import get_container, get_db

router = APIRouter(prefix="/api/v1")
DB = Annotated[Session, Depends(get_db)]
C = Annotated[Container, Depends(get_container)]


# ---- helpers -----------------------------------------------------------------------
def _stats(db: Session, persona_id: str) -> s.PersonaStats:
    by_status = dict(db.execute(
        select(Video.status, func.count()).where(Video.persona_id == persona_id)
        .group_by(Video.status)).all())
    segments = db.scalar(
        select(func.count(Segment.id)).join(Transcript).join(Video)
        .where(Video.persona_id == persona_id)) or 0
    sources = db.scalar(select(func.count(Source.id)).where(Source.persona_id == persona_id)) or 0
    chunks = db.scalar(select(func.count(Chunk.id)).where(Chunk.persona_id == persona_id)) or 0
    return s.PersonaStats(videos_total=sum(by_status.values()), by_status=by_status,
                          segments_total=segments, chunks_total=chunks, sources_total=sources)


def _source_out(db: Session, src: Source) -> s.SourceOut:
    out = s.SourceOut.model_validate(src)
    out.video_count = db.scalar(select(func.count(Video.id)).where(Video.source_id == src.id)) or 0
    return out


def _persona_out(db: Session, p: Persona) -> s.PersonaOut:
    return s.PersonaOut(id=p.id, name=p.name, description=p.description,
                        avatar_url=None, languages=p.language_list,
                        allow_general_knowledge=p.allow_general_knowledge, created_at=p.created_at,
                        updated_at=p.updated_at, last_used_at=p.last_used_at,
                        stats=_stats(db, p.id))


# ---- health ------------------------------------------------------------------------
@router.get("/health", response_model=s.HealthOut, tags=["system"])
def health(c: C):
    return s.HealthOut(status="ok", version=__version__, worker_alive=c.worker.alive,
                       youtube_api_key_configured=c.ingestion.data_api.available,
                       llm_key_configured=getattr(c.llm, "claude", c.llm).configured,
                       transcript_languages=c.settings.language_list,
                       embedding_model=c.embedder.name, answer_model=c.settings.llm_answer_model,
                       scheduler_alive=c.scheduler.alive, auto_sync=c.settings.sync_enabled,
                       sync_interval_hours=c.settings.sync_interval_hours,
                       topic_labels=c.classifier.enabled,
                       answer_engine=getattr(c.llm, "active", "claude"),
                       answer_engine_ready=(getattr(c.llm, "active", "claude") == "none"
                                            or c.llm.configured))


# ---- personas ----------------------------------------------------------------------
@router.post("/personas", response_model=s.PersonaOut, status_code=201, tags=["personas"])
def create_persona(body: s.PersonaCreate, db: DB):
    p = Persona(name=body.name, description=body.description, languages=",".join(body.languages),
                allow_general_knowledge=body.allow_general_knowledge)
    db.add(p)
    db.commit()
    return _persona_out(db, p)


@router.get("/personas", response_model=list[s.PersonaOut], tags=["personas"])
def list_personas(db: DB):
    personas = db.scalars(select(Persona).order_by(
        Persona.last_used_at.desc().nulls_last(), Persona.created_at.desc())).all()
    return [_persona_out(db, p) for p in personas]


@router.get("/personas/{persona_id}", response_model=s.PersonaOut, tags=["personas"])
def get_persona(persona_id: str, db: DB, c: C):
    return _persona_out(db, c.ingestion.get_persona(db, persona_id))


@router.patch("/personas/{persona_id}", response_model=s.PersonaOut, tags=["personas"])
def update_persona(persona_id: str, body: s.PersonaUpdate, db: DB, c: C):
    p = c.ingestion.get_persona(db, persona_id)
    if body.name is not None:
        p.name = body.name.strip()
    if body.description is not None:
        p.description = body.description
    if body.languages is not None:
        p.languages = ",".join(body.languages)
    if body.allow_general_knowledge is not None:
        p.allow_general_knowledge = body.allow_general_knowledge
    db.commit()
    return _persona_out(db, p)


@router.delete("/personas/{persona_id}", status_code=204, tags=["personas"])
def delete_persona(persona_id: str, db: DB, c: C):
    db.delete(c.ingestion.get_persona(db, persona_id))
    db.flush()
    keyword_index.remove_orphans(db)
    db.commit()
    c.vectors.invalidate(persona_id)
    return Response(status_code=204)


# ---- sources -----------------------------------------------------------------------
@router.post("/personas/{persona_id}/sources", response_model=s.AddSourceOut,
             status_code=201, tags=["sources"])
def add_source(persona_id: str, body: s.SourceCreate, db: DB, c: C):
    """Add a YouTube video or channel URL. Videos are *discovered* here; call
    `/videos/ingest` to fetch their transcripts."""
    persona = c.ingestion.get_persona(db, persona_id)
    r = c.ingestion.add_url_source(db, persona, body.url, body.max_videos)
    return s.AddSourceOut(source=_source_out(db, r.source), kind=r.kind, added=r.added,
                          already_present=r.already_present)


@router.post("/personas/{persona_id}/sources/subtitle", response_model=s.VideoOut,
             status_code=201, tags=["sources"])
async def upload_subtitle(
    persona_id: str, db: DB, c: C,
    file: Annotated[UploadFile, File(description=".srt or .vtt file")],
    language: Annotated[str, Form(pattern=r"^[a-z]{2}(-[A-Z]{2})?$")],
    title: Annotated[str, Form(max_length=300)] = "",
    youtube_url: Annotated[str | None, Form()] = None,
    rights_confirmed: Annotated[bool, Form()] = False,
):
    """Upload captions you are allowed to use. Linking a YouTube URL enables timestamp links."""
    persona = c.ingestion.get_persona(db, persona_id)
    limit = c.settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError(ErrorCode.FILE_TOO_LARGE, f"File exceeds {c.settings.max_upload_mb} MB",
                       http_status=413)
    return c.ingestion.add_subtitle_upload(
        db, persona, data, filename=file.filename or "", language_code=language, title=title,
        youtube_url=youtube_url or None, rights_confirmed=rights_confirmed)


@router.get("/personas/{persona_id}/sources", response_model=list[s.SourceOut], tags=["sources"])
def list_sources(persona_id: str, db: DB, c: C):
    c.ingestion.get_persona(db, persona_id)
    sources = db.scalars(select(Source).where(Source.persona_id == persona_id)
                         .order_by(Source.created_at.desc())).all()
    return [_source_out(db, src) for src in sources]


def _get_source(db: Session, source_id: str) -> Source:
    src = db.get(Source, source_id)
    if not src:
        raise NotFoundError("Source", source_id)
    return src


@router.patch("/sources/{source_id}", response_model=s.SourceOut, tags=["sources"])
def update_source(source_id: str, body: s.SourceUpdate, db: DB):
    """Turn automatic re-sync of a channel on or off."""
    src = _get_source(db, source_id)
    if body.sync_enabled is not None:
        src.sync_enabled = body.sync_enabled
    db.commit()
    return _source_out(db, src)


@router.post("/sources/{source_id}/sync", response_model=s.SyncOut, tags=["sources"])
def sync_source(source_id: str, db: DB, c: C):
    """Check a channel for new uploads now (the background agent does this daily).
    New videos and videos still waiting for a transcript are queued for ingestion."""
    src = _get_source(db, source_id)
    result = c.ingestion.sync_source(db, src)
    if result.job is not None:
        c.worker.submit(result.job.id)
    return s.SyncOut(source=_source_out(db, src), new_videos=len(result.new_videos),
                     job=result.job)


# ---- topics (Phase 4.5) --------------------------------------------------------------
@router.get("/personas/{persona_id}/topics", response_model=list[s.TopicOut], tags=["topics"])
def list_topics(persona_id: str, db: DB, c: C):
    """AI-generated topic labels across the persona's videos, most common first."""
    c.ingestion.get_persona(db, persona_id)
    counts = persona_labels(db, persona_id)
    return [s.TopicOut(label=label, videos=n)
            for label, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].casefold()))]


# ---- videos ------------------------------------------------------------------------
@router.get("/personas/{persona_id}/videos", response_model=list[s.VideoOut], tags=["videos"])
def list_videos(persona_id: str, db: DB, c: C, status: str | None = None):
    c.ingestion.get_persona(db, persona_id)
    q = select(Video).where(Video.persona_id == persona_id)
    if status:
        q = q.where(Video.status == status)
    return db.scalars(q.order_by(Video.published_at.desc().nulls_last(),
                                 Video.created_at.desc())).all()


@router.post("/personas/{persona_id}/videos/ingest", response_model=s.JobOut,
             status_code=status.HTTP_202_ACCEPTED, tags=["videos"])
def ingest_videos(persona_id: str, body: s.IngestRequest, db: DB, c: C):
    persona = c.ingestion.get_persona(db, persona_id)
    job = c.ingestion.create_ingest_job(db, persona, body.video_ids, body.retry_failed)
    c.worker.submit(job.id)
    return job


@router.get("/videos/{video_id}", response_model=s.VideoOut, tags=["videos"])
def get_video(video_id: str, db: DB, c: C):
    return c.ingestion.get_video(db, video_id)


@router.get("/videos/{video_id}/transcript", tags=["videos"])
def get_transcript(video_id: str, db: DB, c: C):
    """Transcript in the project's unified format (segments with start/end seconds)."""
    return c.ingestion.unified_transcript(c.ingestion.get_video(db, video_id))


@router.post("/videos/{video_id}/reprocess", response_model=s.VideoOut, tags=["videos"])
def reprocess_video(video_id: str, db: DB, c: C):
    """Re-run cleaning/dedup on the stored raw transcript (no YouTube request), then re-index."""
    return c.ingestion.reprocess_video(db, c.ingestion.get_video(db, video_id))


@router.delete("/videos/{video_id}", status_code=204, tags=["videos"])
def delete_video(video_id: str, db: DB, c: C):
    video = c.ingestion.get_video(db, video_id)
    persona_id = video.persona_id
    db.delete(video)
    db.flush()
    keyword_index.remove_orphans(db)
    db.commit()
    c.vectors.invalidate(persona_id)
    return Response(status_code=204)


# ---- jobs --------------------------------------------------------------------------
@router.get("/jobs/{job_id}", response_model=s.JobOut, tags=["jobs"])
def get_job(job_id: str, db: DB):
    job = db.get(IngestionJob, job_id)
    if not job:
        raise NotFoundError("Job", job_id)
    return job


@router.get("/personas/{persona_id}/jobs", response_model=list[s.JobOut], tags=["jobs"])
def list_jobs(persona_id: str, db: DB, c: C):
    c.ingestion.get_persona(db, persona_id)
    return db.scalars(select(IngestionJob).where(IngestionJob.persona_id == persona_id)
                      .order_by(IngestionJob.created_at.desc()).limit(50)).all()
