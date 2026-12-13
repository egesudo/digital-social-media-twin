"""Load an evaluation corpus into a real app container (temp DB, real chunking/indexing)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select

from ..container import Container
from ..db.models import Chunk, PermissionStatus, Persona, Video, VideoStatus
from .dataset import Dataset

EVAL_PERSONA = "Eval persona"


@dataclass
class LoadedCorpus:
    persona_id: str
    video_db_ids: dict[str, str]   # corpus key -> Video.id
    key_by_db_id: dict[str, str]   # Video.id -> corpus key
    chunks: int


def load_corpus(c: Container, ds: Dataset, *, languages: str = "tr,en") -> LoadedCorpus:
    """Store every transcript through the normal pipeline and index it with the container's
    embedder and chunking settings. Uses a fresh persona each call."""
    with c.session_factory() as db:
        persona = Persona(name=EVAL_PERSONA, languages=languages, allow_general_knowledge=True)
        db.add(persona)
        db.flush()
        ids: dict[str, str] = {}
        for key, v in ds.videos.items():
            video = Video(persona_id=persona.id, youtube_video_id=v.video_id, title=v.title,
                          channel_title="Eval channel", description=v.description,
                          published_at=v.published_at,
                          duration_s=int(v.segments[-1].start + v.segments[-1].duration),
                          status=VideoStatus.FETCHING)
            db.add(video)
            db.flush()
            c.ingestion.store_transcript(db, video, v.raw_transcript(),
                                         PermissionStatus.USER_ATTESTED)
            db.flush()
            c.indexer.index_video(db, video)
            ids[key] = video.id
        db.commit()
        n = db.scalar(select(func.count()).select_from(Chunk)
                      .where(Chunk.persona_id == persona.id)) or 0
        return LoadedCorpus(persona.id, ids, {v: k for k, v in ids.items()}, n)
