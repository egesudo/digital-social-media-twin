"""Tiny, dependency-free Turkish/English language check.

We trust the provider's language code; this only *sanity-checks* it, because YouTube
auto-captions are sometimes mislabelled (e.g. a Turkish talk tagged as 'en').
Supports only the project's two languages; returns None when unsure.
"""

from __future__ import annotations

import re

TR_STOPWORDS = {
    "ve", "bir", "bu", "da", "de", "için", "ile", "çok", "ama", "gibi", "ne", "daha",
    "olarak", "var", "yok", "şey", "ben", "sen", "biz", "siz", "mi", "mı", "mu", "mü",
    "değil", "kadar", "sonra", "şimdi", "yani", "her", "ki", "o", "şu", "nasıl", "neden",
}
EN_STOPWORDS = {
    "the", "and", "is", "to", "of", "a", "in", "that", "it", "you", "for", "this", "with",
    "are", "be", "not", "have", "was", "what", "so", "we", "they", "but", "on", "do",
    "there", "just", "about", "like", "if", "can", "will",
}
TR_CHARS = set("ğışİĞŞ")  # letters that essentially never appear in English text
WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def detect_language(text: str, min_words: int = 20) -> str | None:
    words = [w.lower() for w in WORD_RE.findall(text)]
    if len(words) < min_words:
        return None
    tr = sum(w in TR_STOPWORDS for w in words)
    en = sum(w in EN_STOPWORDS for w in words)
    tr += 2 * sum(any(c in TR_CHARS for c in w) for w in words) / 5  # soft boost
    if tr == en == 0:
        return None
    if tr >= 2 * en and tr >= 2:
        return "tr"
    if en >= 2 * tr and en >= 2:
        return "en"
    return None
