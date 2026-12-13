"""Evaluation dataset: a corpus of transcripts plus gold questions.

Corpus file format (eval/corpus/*.txt), one video per file, easy to write and review:

    id: EvalVid0001
    title: ...
    language: tr
    published: 2023-03-14
    captions: manual | auto
    description: ...
    <blank line>
    paragraph one ...
    <blank line>
    paragraph two ...

Paragraphs become caption segments with deterministic timestamps (a fixed speaking rate),
so evidence phrases in the questions resolve to time ranges without hand-typed times.
"auto" videos are lower-cased and stripped of punctuation like YouTube auto-captions.

Alternatively the body is one "[start+duration] text" line per caption segment, which
keeps real timing; scripts/build_eval_set.py exports ingested videos that way.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..ingestion.providers.base import RawSegment, RawTranscript
from ..rag.text import words

WORDS_PER_SECOND = {"tr": 2.3, "en": 2.6}
PARAGRAPH_PAUSE_S = 0.8
MAX_SEGMENT_WORDS = {"manual": 12, "auto": 8}
LANGUAGE_NAMES = {"tr": "Turkish", "en": "English"}
_AUTO_STRIP = re.compile(r"[.,!?;\"“”()…]|:(?=\s|$)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Exported real transcripts keep their own timing: one "[start+duration] text" per line.
_TIMED_LINE = re.compile(r"^\[(\d+(?:\.\d+)?)\+(\d+(?:\.\d+)?)\]\s?(.*)$")


class DatasetError(ValueError):
    pass


def tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


@dataclass
class CorpusVideo:
    key: str                  # file prefix, e.g. "v01"; questions refer to videos by key
    video_id: str             # stands in for the YouTube id
    title: str
    language: str
    published_at: datetime
    captions: str             # manual | auto
    description: str
    paragraphs: list[str]
    segments: list[RawSegment] = field(default_factory=list)

    def raw_transcript(self) -> RawTranscript:
        return RawTranscript(video_id=self.video_id, language_code=self.language,
                             language_name=LANGUAGE_NAMES.get(self.language, self.language),
                             is_generated=self.captions == "auto", provider="eval_corpus",
                             source_type="youtube_caption", segments=list(self.segments))

    def locate(self, phrase: str) -> tuple[float, float] | None:
        """Time range of the first occurrence of `phrase` (case/punctuation/diacritic-
        insensitive), or None."""
        target = words(phrase)
        if not target:
            return None
        flat: list[tuple[str, int]] = [(w, i) for i, s in enumerate(self.segments)
                                       for w in words(s.text)]
        tokens = [w for w, _ in flat]
        n = len(target)
        for start in range(len(tokens) - n + 1):
            if tokens[start:start + n] == target:
                first, last = self.segments[flat[start][1]], self.segments[flat[start + n - 1][1]]
                return first.start, last.start + last.duration
        return None

    def count(self, phrase: str) -> int:
        target, tokens = words(phrase), words(" ".join(s.text for s in self.segments))
        n = len(target)
        return sum(1 for i in range(len(tokens) - n + 1) if tokens[i:i + n] == target)


def _split_words(sentence_words: list[str], max_words: int) -> list[list[str]]:
    parts = max(1, math.ceil(len(sentence_words) / max_words))
    size = math.ceil(len(sentence_words) / parts)
    return [sentence_words[i:i + size] for i in range(0, len(sentence_words), size)]


def build_segments(paragraphs: list[str], language: str, captions: str) -> list[RawSegment]:
    rate = WORDS_PER_SECOND.get(language, 2.5)
    max_words = MAX_SEGMENT_WORDS.get(captions, 12)
    t, out = 0.5, []
    for para in paragraphs:
        for sentence in _SENTENCE.split(para.strip()):
            for piece in _split_words(sentence.split(), max_words):
                text = " ".join(piece)
                if captions == "auto":
                    text = _AUTO_STRIP.sub("", tr_lower(text) if language == "tr" else text.lower())
                dur = round(max(1.2, len(piece) / rate), 2)
                out.append(RawSegment(text=text, start=round(t, 2), duration=dur))
                t += dur
        t += PARAGRAPH_PAUSE_S
    return out


def parse_corpus_file(path: Path) -> CorpusVideo:
    head, _, body = path.read_text(encoding="utf-8").replace("\r\n", "\n").partition("\n\n")
    meta: dict[str, str] = {}
    for line in head.splitlines():
        k, sep, v = line.partition(":")
        if not sep:
            raise DatasetError(f"{path.name}: bad header line {line!r}")
        meta[k.strip().lower()] = v.strip()
    missing = {"id", "title", "language", "published"} - meta.keys()
    if missing:
        raise DatasetError(f"{path.name}: missing header field(s) {sorted(missing)}")
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    timed = [_TIMED_LINE.match(ln) for ln in lines]
    explicit = bool(lines) and all(timed)
    paragraphs = ([m.group(3) for m in timed] if explicit
                  else [p.strip() for p in body.split("\n\n") if p.strip()])
    if not paragraphs:
        raise DatasetError(f"{path.name}: no transcript text")
    captions = meta.get("captions", "manual")
    if captions not in MAX_SEGMENT_WORDS:
        raise DatasetError(f"{path.name}: captions must be manual or auto")
    published = datetime.fromisoformat(meta["published"])
    video = CorpusVideo(
        key=path.stem.split("-", 1)[0], video_id=meta["id"], title=meta["title"],
        language=meta["language"], captions=captions, description=meta.get("description", ""),
        published_at=published if published.tzinfo else published.replace(tzinfo=UTC),
        paragraphs=paragraphs)
    video.segments = ([RawSegment(m.group(3), float(m.group(1)), float(m.group(2)))
                       for m in timed] if explicit
                      else build_segments(paragraphs, video.language, captions))
    return video


@dataclass
class Evidence:
    video: str               # corpus key
    phrase: str
    start: float = 0.0
    end: float = 0.0


@dataclass
class Question:
    id: str
    category: str
    lang: str
    question: str
    expect_abstain: bool | None
    videos: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    must_mention: list[list[str]] = field(default_factory=list)
    must_not_mention: list[str] = field(default_factory=list)
    history: list[tuple[str, str]] = field(default_factory=list)
    standalone: str | None = None

    @property
    def search_query(self) -> str:
        """What retrieval should search for: the rewritten follow-up when there is one."""
        return self.standalone or self.question

    @property
    def answerable(self) -> bool:
        return bool(self.evidence)


@dataclass
class Dataset:
    name: str
    videos: dict[str, CorpusVideo]
    questions: list[Question]

    def video_by_id(self, video_id: str) -> CorpusVideo | None:
        return next((v for v in self.videos.values() if v.video_id == video_id), None)


def _parse_question(d: dict, videos: dict[str, CorpusVideo]) -> Question:
    exp = d.get("expect", {})
    q = Question(id=d["id"], category=d.get("category", "general"), lang=d.get("lang", "tr"),
                 question=d["question"], expect_abstain=exp.get("abstain"),
                 videos=list(exp.get("videos", [])),
                 must_mention=[list(g) for g in exp.get("must_mention", [])],
                 must_not_mention=list(exp.get("must_not_mention", [])),
                 history=[(r, t) for r, t in d.get("history", [])],
                 standalone=d.get("standalone"))
    for key in q.videos:
        if key not in videos:
            raise DatasetError(f"{q.id}: unknown video {key!r}")
    for key, phrase in exp.get("evidence", []):
        video = videos.get(key)
        if video is None:
            raise DatasetError(f"{q.id}: unknown evidence video {key!r}")
        span = video.locate(phrase)
        if span is None:
            raise DatasetError(f"{q.id}: phrase not found in {key}: {phrase!r}")
        q.evidence.append(Evidence(key, phrase, *span))
    if q.expect_abstain is True and q.evidence:
        raise DatasetError(f"{q.id}: an abstain question cannot have evidence")
    return q


def load_dataset(root: Path) -> Dataset:
    """root holds corpus/*.txt and questions.json."""
    files = sorted((root / "corpus").glob("*.txt"))
    if not files:
        raise DatasetError(f"no corpus files in {root / 'corpus'}")
    videos: dict[str, CorpusVideo] = {}
    for f in files:
        v = parse_corpus_file(f)
        if v.key in videos:
            raise DatasetError(f"duplicate video key {v.key}")
        videos[v.key] = v
    data = json.loads((root / "questions.json").read_text(encoding="utf-8"))
    questions = [_parse_question(d, videos) for d in data["questions"]]
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise DatasetError("duplicate question ids")
    return Dataset(name=root.name, videos=videos, questions=questions)
