"""Free topic labels: TF-IDF keywords per video, no language model (Phase 7).

For each of a persona's videos, the words and two-word phrases that are frequent in that
video but rare across the creator's other videos become its labels ("Uzaktan çalışma",
"Kahve"). The video's summary becomes its most representative transcript passage, quoted
verbatim (so nothing is put in the creator's mouth).

Turkish is agglutinative ("çalışma", "çalışmak", "çalışıyorum"), so words are grouped by
their first STEM_CHARS folded letters, a crude but effective stem for Turkish and English;
the label shows the most common spelling. Compared with model-written labels these are
rougher (no synonyms merged, no abstraction to a broader subject), but free and instant.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from .text import fold

STEM_CHARS = 5  # "F5" stemming, a common baseline for Turkish retrieval
MIN_WORD_CHARS = 4
MAX_TOPICS = 4
EXCERPT_WORDS = 30
BIGRAM_BOOST = 1.6
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)

# Function words and spoken fillers; matched after folding, so diacritics don't matter.
_STOP_RAW = """
acaba ama ancak aslinda bana bazi belki ben bence beni benim bile bir biraz birisi birkac
biz bize bizim boyle bu buna bunda bundan bunlar bunu bunun burada cok cunku da daha dahi
de defa degil diger diye dolayi edecek eden eder etmek ettim gene gibi hala hangi hani hem
hep hepsi her herkes herhangi hic icin ile ise iste ise kadar kendi kez ki kim kimse mi mu
nasil ne neden nerede niye o olan olarak oldu oldugu olmak olsun olur onlar onu onun orada
oysa oyle pek peki sanki sen siz sey seyler simdi sonra su suna sunu tabii tamam tum ve veya
ya yani yine zaten evet hayir arkadaslar bakin diyorum soyle soyledim yapiyorum yapmak
yaptim yapmis gercekten sadece baya falan filan aynen ondan icinde uzerine gore oluyor
olabilir olacak olmasi olmayan diyor dedim dedi geliyor gidiyor istiyorum istiyor
biliyorum bilmiyorum dusunuyorum bilirsiniz gelince bugun yaklasik genelde kesinlikle
about above actually after again against also always another anything around because been
before being below between both could didn does doing done down during each even every
from further going gonna have having here into itself just know like little maybe more
most much must myself never only other ought ours ourselves over really right same should
some something still such than that their theirs them themselves then there these they
thing things think this those through today too under until very want wanna well were
what when where which while who whom whose will with would yeah your yours yourself okay
people pretty actually basically literally stuff kind sort lot lots get got make made say
said see seen tell told thank thanks video videos channel subscribe today welcome guys
first second third last next worked work works working week weeks year years month months
once yerine guzel iyi kotu buyuk kucuk yeni eski ilk ikinci ucuncu son baska ayni neler
sey dedim diyordum gibiydi gerek lazim olmuyor degistirdi baktim bekledim aylarca gunler
"""
STOPWORDS = {fold(w) for w in _STOP_RAW.split()}
# words like "video" are about the medium, not the topic, in any language
STOPWORDS |= {fold(w) for w in ("video", "videoda", "videoyu", "videolar", "kanal", "kanalima",
                                  "abone", "izleyici", "merhaba", "selam", "hosgeldiniz")}


@dataclass
class VideoKeywords:
    topics: list[str]
    excerpt: str


def _tokens(text: str) -> list[tuple[str, str]]:
    """(stem key, surface form) for content words, in order; stopwords become ('', '')
    so they still break up two-word phrases."""
    out = []
    for w in _WORD_RE.findall(text):
        f = fold(w)
        if len(f) < MIN_WORD_CHARS or f in STOPWORDS:
            out.append(("", ""))
        else:
            out.append((f[:STEM_CHARS], w.lower() if not w.isupper() else w))
    return out


def _terms(toks: list[tuple[str, str]]) -> Counter[str]:
    c: Counter[str] = Counter(k for k, _ in toks if k)
    for (k1, _), (k2, _) in zip(toks, toks[1:]):
        if k1 and k2 and k1 != k2:
            c[f"{k1} {k2}"] += 1
    return c


def _display(term: str, surfaces: dict[str, Counter[str]], turkish: bool) -> str:
    label = " ".join(surfaces[k].most_common(1)[0][0] for k in term.split(" "))
    first = label[:1]
    if turkish and first in "iı":
        first = "İ" if first == "i" else "I"  # Turkish dotted/dotless capitals
    return first.upper() + label[1:]


def _is_turkish(text: str) -> bool:
    return any(c in "ğışİĞŞ" for c in text)


def keyword_topics(docs: dict[str, str], max_topics: int = MAX_TOPICS) -> dict[str, VideoKeywords]:
    """docs: video id → transcript text (all videos of one persona)."""
    tokens = {vid: _tokens(text) for vid, text in docs.items()}
    surfaces: dict[str, Counter[str]] = {}
    for toks in tokens.values():
        for k, s in toks:
            if k:
                surfaces.setdefault(k, Counter())[s] += 1
    terms = {vid: _terms(toks) for vid, toks in tokens.items()}
    df: Counter[str] = Counter()
    for tc in terms.values():
        df.update(tc.keys())
    n = len(docs)

    out: dict[str, VideoKeywords] = {}
    for vid, tc in terms.items():
        total = sum(v for t, v in tc.items() if " " not in t) or 1
        weights: dict[str, float] = {}
        for term, count in tc.items():
            is_bigram = " " in term
            if is_bigram and count < 2:
                continue  # a phrase said once is not a topic
            idf = math.log((n + 1) / (df[term] + 1)) + 1.0
            weights[term] = (count / total) * idf * (BIGRAM_BOOST if is_bigram else 1.0)
        chosen: list[str] = []
        for term, _ in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0])):
            parts = term.split(" ")
            if any(p in c.split(" ") for c in chosen for p in parts):
                continue  # "uzaktan çalışma" already covers "çalışma"
            chosen.append(term)
            if len(chosen) == max_topics:
                break
        turkish = _is_turkish(docs[vid])
        out[vid] = VideoKeywords([_display(t, surfaces, turkish) for t in chosen],
                                 representative_excerpt(docs[vid], weights))
    return out


def representative_excerpt(text: str, weights: dict[str, float],
                           size: int = EXCERPT_WORDS) -> str:
    """The `size`-word window of the transcript that carries the most keyword weight."""
    words = text.split()
    if len(words) <= size:
        return " ".join(words)
    best, best_score = 0, -1.0
    for start in range(0, len(words) - size + 1, max(1, size // 3)):
        keys = {fold(w)[:STEM_CHARS] for w in words[start:start + size]}
        score = sum(weights.get(k, 0.0) for k in keys)
        if score > best_score:
            best, best_score = start, score
    piece = " ".join(words[best:best + size])
    return ("…" if best > 0 else "") + piece + ("…" if best + size < len(words) else "")
