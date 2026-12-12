"""Transcript processing pipeline.

    RawTranscript
      → clean            (HTML entities, [Music]/[Müzik] tags, ♪, speaker markers, whitespace)
      → normalise times  (end = min(start+duration, next.start); monotonic; rounded)
      → de-duplicate     (exact repeats, rolling auto-caption repeats, overlapping words)
      → detect language  (sanity check of the provider's label)
      → hash             (content hash for re-fetch de-duplication)
    = ProcessedTranscript, ready for storage (and for chunking in Phase 3)

All functions are pure (no I/O), which keeps them trivially testable.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field

from .language import detect_language
from .providers.base import RawSegment, RawTranscript

# Sound/annotation tags in captions: [Music], [Müzik], [Alkış], [Applause], (laughs)…
BRACKET_TAG_RE = re.compile(r"\[[^\]]{0,40}\]|\((?:music|müzik|alkış|applause|laughter|"
                            r"laughs|gülüşmeler|kahkaha)\)", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
MUSIC_RE = re.compile(r"[♪♫]+")
SPEAKER_MARK_RE = re.compile(r"^\s*(?:>>|-)\s*")
WS_RE = re.compile(r"\s+")
NORM_RE = re.compile(r"[^\w\s]", re.UNICODE)
MIN_OVERLAP_WORDS = 3


@dataclass
class Segment:
    text: str
    start: float
    end: float

    def to_dict(self) -> dict:
        return {"text": self.text, "start": self.start, "end": self.end}


@dataclass
class ProcessedTranscript:
    segments: list[Segment]
    detected_language: str | None
    content_hash: str
    stats: dict = field(default_factory=dict)


# ---- stage 1: clean ------------------------------------------------------------------
def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = HTML_TAG_RE.sub(" ", text)
    text = BRACKET_TAG_RE.sub(" ", text)
    text = MUSIC_RE.sub(" ", text)
    text = SPEAKER_MARK_RE.sub("", text)
    return WS_RE.sub(" ", text).strip()


# ---- stage 2: timestamps -------------------------------------------------------------
def normalize_timestamps(raw: list[RawSegment]) -> list[Segment]:
    """Convert (start, duration) to (start, end) without overlaps.

    youtube-transcript-api documents that `duration` is on-screen time, so consecutive
    snippets overlap. We cut each segment's end at the next segment's start.
    """
    ordered = sorted(raw, key=lambda s: s.start)  # stable: keeps original order on ties
    out: list[Segment] = []
    for i, seg in enumerate(ordered):
        start = max(0.0, float(seg.start))
        end = start + max(0.0, float(seg.duration))
        if i + 1 < len(ordered):
            nxt = max(0.0, float(ordered[i + 1].start))
            if nxt > start:
                end = min(end, nxt)
        out.append(Segment(text=seg.text, start=round(start, 2), end=round(max(end, start), 2)))
    return out


# ---- stage 3: de-duplication -----------------------------------------------------------
def _norm(text: str) -> str:
    return WS_RE.sub(" ", NORM_RE.sub(" ", text.lower())).strip()


def dedupe_segments(segments: list[Segment]) -> tuple[list[Segment], int]:
    """Remove caption repetition while keeping time ranges intact.

    Cases (prev → curr):
      exact / contained   "hello world" → "hello world"          merge into prev
      rolling growth      "hello"       → "hello world"          replace prev text, extend
      word overlap        "a b c d e"   → "c d e f g"            keep only "f g"
    Returns (segments, number_of_segments_removed).
    """
    out: list[Segment] = []
    removed = 0
    for seg in segments:
        if not out:
            out.append(Segment(seg.text, seg.start, seg.end))
            continue
        prev = out[-1]
        pn, cn = _norm(prev.text), _norm(seg.text)
        if not cn or cn == pn or (len(cn) > 0 and f" {cn} " in f" {pn} "):
            prev.end = max(prev.end, seg.end)
            removed += 1
            continue
        if pn and cn.startswith(pn + " "):
            prev.text = seg.text
            prev.end = max(prev.end, seg.end)
            removed += 1
            continue
        pw, cw = pn.split(), cn.split()
        overlap = 0
        for k in range(min(len(pw), len(cw) - 1), MIN_OVERLAP_WORDS - 1, -1):
            if pw[-k:] == cw[:k]:
                overlap = k
                break
        if overlap:
            # Drop the first `overlap` words of the original (un-normalised) text.
            words = seg.text.split()
            seg = Segment(" ".join(words[overlap:]), seg.start, seg.end)
        out.append(Segment(seg.text, seg.start, seg.end))
    return out, removed


# ---- orchestration ---------------------------------------------------------------------
def content_hash(segments: list[Segment]) -> str:
    joined = "\n".join(_norm(s.text) for s in segments)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def process(raw: RawTranscript) -> ProcessedTranscript:
    cleaned = [RawSegment(clean_text(s.text), s.start, s.duration) for s in raw.segments]
    non_empty = [s for s in cleaned if s.text]
    timed = normalize_timestamps(non_empty)
    deduped, merged = dedupe_segments(timed)
    final = [s for s in deduped if s.text]

    sample = " ".join(s.text for s in final[:400])
    detected = detect_language(sample)
    provider_lang = raw.language_code.split("-")[0].lower()
    stats = {
        "input_segments": len(raw.segments),
        "empty_removed": len(raw.segments) - len(non_empty),
        "duplicates_merged": merged + (len(deduped) - len(final)),
        "output_segments": len(final),
        "duration_covered_s": round(final[-1].end - final[0].start, 2) if final else 0.0,
        "language_mismatch": bool(detected and detected != provider_lang),
    }
    return ProcessedTranscript(segments=final, detected_language=detected,
                               content_hash=content_hash(final), stats=stats)
