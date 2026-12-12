"""Make a processed transcript searchable: chunk → embed → store → keyword-index.

Idempotent: re-indexing a video replaces its chunks. Changing the embedding model only
requires `reindex_persona` (transcripts are kept; nothing is re-fetched from YouTube).
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..db.models import Chunk, Video, VideoStatus
from ..errors import AppError, ErrorCode
from ..ingestion.service import primary_transcript
from . import keyword_index
from .chunking import SegmentView, chunk_segments
from .embeddings import Embedder
from .vector_index import VectorIndex

log = logging.getLogger(__name__)


class IndexingService:
    def __init__(self, settings: Settings, embedder: Embedder, vectors: VectorIndex):
        self.settings = settings
        self.embedder = embedder
        self.vectors = vectors

    def _drop_chunks(self, db: Session, video_id: str) -> None:
        ids = list(db.scalars(select(Chunk.id).where(Chunk.video_id == video_id)))
        if ids:
            keyword_index.remove(db, ids)
            db.execute(delete(Chunk).where(Chunk.video_id == video_id))

    def index_video(self, db: Session, video: Video) -> int:
        """Returns the number of chunks created. Caller commits."""
        transcript = primary_transcript(video)
        if transcript is None or not transcript.segments:
            raise AppError(ErrorCode.NOT_INDEXED, "Video has no transcript to index")

        drafts = chunk_segments(
            [SegmentView(s.idx, s.start_s, s.end_s, s.text) for s in transcript.segments],
            target_words=self.settings.chunk_target_words,
            max_seconds=self.settings.chunk_max_seconds,
            overlap=self.settings.chunk_overlap_segments,
        )
        # The title gives short chunks context ("…as I said, it won't") for the embedding;
        # it is NOT part of the chunk text shown to the model or user.
        vectors = self.embedder.embed_passages([f"{video.title}\n{d.text}" for d in drafts])

        self._drop_chunks(db, video.id)
        keyword_index.remove_orphans(db)  # FTS rows of chunks cascaded away with old transcripts
        language = (transcript.detected_language or transcript.language_code).split("-")[0]
        chunks = [
            Chunk(persona_id=video.persona_id, video_id=video.id, transcript_id=transcript.id,
                  seq=d.seq, seg_start_idx=d.seg_start_idx, seg_end_idx=d.seg_end_idx,
                  start_s=d.start, end_s=d.end, text=d.text, token_estimate=d.token_estimate,
                  language_code=language, published_at=video.published_at,
                  embedding=vec.astype("float32").tobytes(),
                  embedding_model=self.embedder.name)
            for d, vec in zip(drafts, vectors, strict=True)
        ]
        db.add_all(chunks)
        db.flush()
        keyword_index.add(db, video.persona_id,
                          [(c.id, f"{video.title} {c.text}") for c in chunks])
        video.status = VideoStatus.INDEXED
        video.error_code = video.error_detail = None
        self.vectors.invalidate(video.persona_id)
        log.info("indexed video=%s chunks=%d model=%s", video.id, len(chunks), self.embedder.name)
        return len(chunks)

    def try_index_video(self, db: Session, video: Video) -> bool:
        """Index, but never lose the transcript if embedding fails: the video stays
        'processed' with an error code and can be re-indexed later."""
        try:
            self.index_video(db, video)
            return True
        except AppError as exc:
            video.status = VideoStatus.PROCESSED
            video.error_code, video.error_detail = exc.code.value, exc.message
            log.warning("indexing failed video=%s: %s", video.id, exc.message)
            return False

    def reindex_persona(self, db: Session, persona_id: str) -> dict:
        videos = db.scalars(select(Video).where(
            Video.persona_id == persona_id,
            Video.status.in_([VideoStatus.PROCESSED, VideoStatus.INDEXED]))).all()
        ok = sum(self.try_index_video(db, v) for v in videos)
        db.commit()
        chunks = db.scalar(select(func.count(Chunk.id)).where(Chunk.persona_id == persona_id))
        return {"videos": len(videos), "indexed": ok, "failed": len(videos) - ok,
                "chunks": chunks or 0}
