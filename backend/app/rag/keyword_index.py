"""BM25 keyword search with SQLite FTS5.

Why keep keyword search next to embeddings ("hybrid retrieval"): embeddings are good at
meaning but weak at exact names, numbers and rare terms ("GPT-5", "Ankara", "Rust").

Turkish is agglutinative ("yazılımcıların" = yazılım+cı+lar+ın), so exact token match
misses most inflections. We index folded text and query with 5-letter prefixes
("yazil*"), a simple, well-studied stemming substitute for Turkish IR.

FTS5 is SQLite-only; the PostgreSQL migration will swap this class for tsvector/pg_trgm.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .text import PREFIX_LEN, fold, keyword_terms

DDL = ("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
       "body, chunk_id UNINDEXED, persona_id UNINDEXED, "
       "tokenize='unicode61 remove_diacritics 2')")


def ensure_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(DDL)


def build_match_query(query: str) -> str | None:
    terms = keyword_terms(query)
    if not terms:
        return None
    parts = [f'"{t[:PREFIX_LEN]}"*' if len(t) > PREFIX_LEN else f'"{t}"' for t in terms]
    return " OR ".join(parts)


def add(db: Session, persona_id: str, rows: list[tuple[str, str]]) -> None:
    """rows: (chunk_id, searchable text)."""
    if rows:
        db.execute(text("INSERT INTO chunks_fts(body, chunk_id, persona_id) "
                        "VALUES (:body, :cid, :pid)"),
                   [{"body": fold(body), "cid": cid, "pid": persona_id} for cid, body in rows])


def remove(db: Session, chunk_ids: list[str]) -> None:
    for i in range(0, len(chunk_ids), 500):
        batch = chunk_ids[i:i + 500]
        params = {f"c{k}": cid for k, cid in enumerate(batch)}
        placeholders = ",".join(f":c{k}" for k in range(len(batch)))
        db.execute(text(f"DELETE FROM chunks_fts WHERE chunk_id IN ({placeholders})"), params)


def remove_orphans(db: Session) -> None:
    db.execute(text("DELETE FROM chunks_fts WHERE chunk_id NOT IN (SELECT id FROM chunks)"))


def search(db: Session, persona_id: str, query: str, limit: int) -> list[tuple[str, float]]:
    """Returns [(chunk_id, bm25_score)] best first. FTS5's bm25() is *lower = better*;
    we negate it so higher = better like every other score in the pipeline."""
    match = build_match_query(query)
    if match is None:
        return []
    rows = db.execute(text(
        "SELECT f.chunk_id, bm25(chunks_fts) AS score FROM chunks_fts f "
        "JOIN chunks c ON c.id = f.chunk_id "     # join drops rows of deleted chunks
        "WHERE chunks_fts MATCH :match AND f.persona_id = :pid "
        "ORDER BY score LIMIT :limit"),
        {"match": match, "pid": persona_id, "limit": limit}).all()
    return [(cid, -float(score)) for cid, score in rows]
