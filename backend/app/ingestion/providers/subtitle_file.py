"""SRT / WebVTT subtitle-file provider (no external dependency).

This is the fully-authorized ingestion path: the user uploads captions they are allowed
to use (e.g. exported from their own channel in YouTube Studio).

Handles what real files contain: UTF-8 BOM, Windows CRLF line endings, Turkish
Windows-1254 encoding, cue numbers, VTT headers/NOTE/STYLE/REGION blocks, cue settings,
inline tags (<c>, <i>, <00:00:01.000>), and HTML entities.
"""

from __future__ import annotations

import hashlib
import html
import re

from ...errors import AppError, ErrorCode
from .base import RawSegment, RawTranscript

TIMING_RE = re.compile(
    r"(?P<s>(?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*(?P<e>(?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})"
)
TAG_RE = re.compile(r"<[^>]+>")
VTT_SKIP_BLOCKS = ("NOTE", "STYLE", "REGION")


def decode_bytes(data: bytes) -> str:
    """Decode subtitle bytes. Tries UTF-8 (with/without BOM), then Turkish Windows-1254,
    then Latin-1 (which never fails)."""
    for enc in ("utf-8-sig", "cp1254", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise AppError(ErrorCode.INVALID_SUBTITLE_FILE, "Could not decode file")  # pragma: no cover


def parse_timestamp(ts: str) -> float:
    ts = ts.replace(",", ".")
    parts = ts.split(":")
    if len(parts) == 2:
        h, (m, s) = 0, parts
    else:
        h, m, s = parts
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_subtitles(text: str) -> tuple[list[RawSegment], str]:
    """Parse SRT or VTT text. Returns (segments, format)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    fmt = "vtt" if text.lstrip().startswith("WEBVTT") else "srt"
    segments: list[RawSegment] = []

    for block in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in block.strip().split("\n") if ln.strip()]
        if not lines:
            continue
        if lines[0].startswith("WEBVTT") or lines[0].split(" ")[0] in VTT_SKIP_BLOCKS:
            continue
        timing_idx = next((i for i, ln in enumerate(lines) if TIMING_RE.search(ln)), None)
        if timing_idx is None:
            continue  # cue number on its own, stray text, etc.
        m = TIMING_RE.search(lines[timing_idx])
        start, end = parse_timestamp(m["s"]), parse_timestamp(m["e"])
        body = " ".join(lines[timing_idx + 1:])
        body = html.unescape(TAG_RE.sub("", body)).strip()
        if not body:
            continue
        segments.append(RawSegment(text=body, start=start, duration=max(0.0, end - start)))

    if not segments:
        raise AppError(ErrorCode.INVALID_SUBTITLE_FILE,
                       "No subtitle cues found; is this a valid .srt or .vtt file?")
    return segments, fmt


class SubtitleFileProvider:
    name = "subtitle_file"
    source_type = "uploaded_subtitle"

    def parse(self, data: bytes, *, language_code: str, video_id: str | None = None,
              filename: str = "") -> RawTranscript:
        if filename and not filename.lower().endswith((".srt", ".vtt")):
            raise AppError(ErrorCode.INVALID_SUBTITLE_FILE, "Only .srt and .vtt files are supported")
        segments, _fmt = parse_subtitles(decode_bytes(data))
        file_id = video_id or "file_" + hashlib.sha256(data).hexdigest()[:16]
        return RawTranscript(
            video_id=file_id, language_code=language_code, language_name=language_code,
            is_generated=False, provider=self.name, source_type=self.source_type,
            segments=segments,
        )
