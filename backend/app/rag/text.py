"""Text helpers shared by keyword search, chunking and answer validation.

Turkish needs care:
- Python's "İ".lower() is "i̇" (i + combining dot), and "I".lower() is "i" (not "ı").
- Users often type without Turkish letters ("yazilim" for "yazılım").
So for *matching* (never for display) we fold everything to a plain ASCII-ish form:
ı/İ/I→i, ş→s, ğ→g, ç→c, ö→o, ü→u, and strip other diacritics.
"""

from __future__ import annotations

import re
import unicodedata

from ..ingestion.language import EN_STOPWORDS, TR_STOPWORDS

_TR_MAP = str.maketrans({"ı": "i", "İ": "i", "I": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g",
                         "ç": "c", "Ç": "c", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u"})
_WORD_RE = re.compile(r"\w+", re.UNICODE)
STOPWORDS = {w.translate(_TR_MAP) for w in TR_STOPWORDS | EN_STOPWORDS}
PREFIX_LEN = 5  # "F5" stemming: first 5 letters work well as a Turkish stem for search


def fold(text: str) -> str:
    """Lowercase + Turkish-aware diacritic folding, for matching only."""
    text = text.translate(_TR_MAP).lower()
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    return _WORD_RE.findall(fold(text))


def keyword_terms(query: str, max_terms: int = 16) -> list[str]:
    """Search terms for BM25: folded words minus stopwords, de-duplicated."""
    out: list[str] = []
    for w in words(query):
        if len(w) < 2 or w in STOPWORDS or (w.isdigit() and len(w) < 3):
            continue
        if w not in out:
            out.append(w)
    return out[:max_terms]


def estimate_tokens(text: str) -> int:
    """Cheap token estimate. Turkish tokenises denser than English, so ~3 chars/token is a
    deliberately conservative average for TR/EN mixed content. Used only for budgeting;
    real usage is read from the API response."""
    return max(1, len(text) // 3)
