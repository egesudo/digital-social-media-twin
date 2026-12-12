"""Segment → chunk grouping.

A chunk is the unit we embed, retrieve and cite. Size is the most important RAG knob:
too small → fragments without context; too large → diluted embeddings and wasted tokens.
Defaults (~140 words, ≤75 s, 1-segment overlap) are a starting point for Phase 5 tuning.

Auto-captions usually have no punctuation, so we cut by size/time, but prefer to end a
chunk on a segment that ends a sentence when one is close to the target.
"""

from __future__ import annotations

from dataclasses import dataclass

from .text import estimate_tokens

SENTENCE_END = (".", "!", "?", "…")


@dataclass(frozen=True)
class SegmentView:
    idx: int
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class ChunkDraft:
    seq: int
    seg_start_idx: int
    seg_end_idx: int  # inclusive
    start: float
    end: float
    text: str
    token_estimate: int


def chunk_segments(segments: list[SegmentView], *, target_words: int = 140,
                   max_seconds: float = 75.0, overlap: int = 1) -> list[ChunkDraft]:
    if not segments:
        return []
    overlap = max(0, overlap)
    chunks: list[ChunkDraft] = []
    i = 0
    n = len(segments)
    while i < n:
        j = i
        n_words = len(segments[i].text.split())
        # grow the window until size or time limit
        while j + 1 < n:
            nxt = segments[j + 1]
            too_long = nxt.end - segments[i].start > max_seconds
            enough = n_words >= target_words
            # past 70% of target, stop early at a sentence boundary
            at_boundary = (n_words >= 0.7 * target_words
                           and segments[j].text.rstrip().endswith(SENTENCE_END))
            if too_long or enough or at_boundary:
                break
            j += 1
            n_words += len(nxt.text.split())
        window = segments[i:j + 1]
        text = " ".join(s.text for s in window)
        chunks.append(ChunkDraft(seq=len(chunks), seg_start_idx=window[0].idx,
                                 seg_end_idx=window[-1].idx, start=window[0].start,
                                 end=window[-1].end, text=text,
                                 token_estimate=estimate_tokens(text)))
        if j + 1 >= n:
            break
        # next window starts `overlap` segments back, but always moves forward
        i = max(i + 1, j + 1 - overlap)
    return chunks
