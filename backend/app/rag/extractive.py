"""Free excerpt mode: answer with the creator's own words, without any language model.

The retriever (multilingual embeddings + cross-encoder reranker, both local) already finds
the passages a model would have been given. Instead of having a model write prose from
them, we show the best ones verbatim, each with its video and timestamp. That keeps the
core rules by construction: every claim is `excerpt` (the creator's exact words, nothing
attributed that wasn't said), and when the best passage scores below the calibrated
reranker threshold the persona abstains.

What is given up compared with a model: no synthesis across passages, no answer in the
question's language when the creator spoke the other one, no interpretation claims, and
no suggested follow-up questions.
"""

from __future__ import annotations

from ..config import Settings
from ..errors import AppError
from .rerank import Reranker
from .retrieval import EvidenceBlock, RetrievalResult
from .text import fold, words
from .validation import ValidatedAnswer, ValidatedClaim

# Follow-ups that only make sense with the previous question ("and for juniors?").
_FOLLOWUP_WORDS = {fold(w) for w in (
    "peki", "ya", "ve", "hani", "o", "onu", "bunu", "şunu", "bu", "şu", "onlar", "orada",
    "neden", "nasıl", "and", "what", "about", "that", "this", "it", "they", "them", "why",
    "how", "also", "so")}
SHORT_FOLLOWUP_WORDS = 6


def followup_query(history: list[tuple[str, str]], question: str) -> str:
    """Model-free stand-in for the query rewrite: a short follow-up is searched together
    with the previous question, so "peki gençler için?" still finds the right videos.

    The joined query can also pull a self-contained new question ("Hangi partiyi
    destekliyorsun?") towards the previous topic, so its passages are re-checked against
    the bare question with `recheck_followup`."""
    prev = next((text for role, text in reversed(history) if role == "user"), None)
    if not prev:
        return question
    toks = words(question)
    if len(toks) <= SHORT_FOLLOWUP_WORDS or (toks and toks[0] in _FOLLOWUP_WORDS):
        return f"{prev} {question}"
    return question


def threshold(block: EvidenceBlock, settings: Settings, language: str | None) -> float:
    """The cross-encoder scores a passage in the other language lower for the same relevance
    (eval/: "Almancayı nasıl öğrendin?" vs the English video −7.7, the same question in
    English +0.7), so cross-lingual passages get their own, lower bar. None of the 13
    must-abstain probes had a cross-lingual best passage."""
    if language and block.language and block.language != language:
        return settings.min_rerank_score_cross_lingual
    return settings.min_rerank_score


def recheck_followup(reranker: Reranker | None, question: str, retrieval: RetrievalResult,
                     settings: Settings, language: str | None = None) -> None:
    """After a joined follow-up search, keep only passages that the bare question itself
    scores above the abstention threshold. Measured on the eval corpus: real follow-ups
    score -4.1 to +1.7 against their passage, an unrelated new question about -11."""
    if reranker is None or not retrieval.evidence:
        return
    try:
        own = reranker.scores(question, [b.text for b in retrieval.evidence])
    except AppError:
        return  # same policy as retrieval: a reranker failure never fails the question
    kept = []
    for block, score in zip(retrieval.evidence, own):
        if score >= threshold(block, settings, language):
            block.rerank = min(block.rerank, score) if block.rerank is not None else score
            kept.append(block)
    retrieval.evidence = kept


def gate_closed(retrieval: RetrievalResult, settings: Settings,
                language: str | None = None) -> bool:
    """No evidence, or the reranker says the best passage does not answer the question.
    Only the best passage decides: a weaker passage in the other language must not open
    the gate through its lower bar (eval/ a07 did exactly that)."""
    if not retrieval.evidence:
        return True
    scored = [b for b in retrieval.evidence if b.rerank is not None]
    if not scored:  # reranker off or failed: no score gate
        return False
    best = max(scored, key=lambda b: b.rerank)
    return best.rerank < threshold(best, settings, language)


def chosen_passages(evidence: list[EvidenceBlock], settings: Settings,
                    language: str | None = None) -> list[EvidenceBlock]:
    """The best passage, plus others that score close to it (within the margin)."""
    if not evidence:
        return []
    scored = [b for b in evidence if b.rerank is not None]
    if not scored:  # reranker off or failed: retrieval order is all we have
        return evidence[: settings.extractive_max_passages]
    top = max(b.rerank for b in scored)
    keep = [b for b in scored
            if b.rerank >= max(threshold(b, settings, language), top - settings.extractive_margin)]
    keep.sort(key=lambda b: -b.rerank)
    return keep[: settings.extractive_max_passages]


def extractive_answer(retrieval: RetrievalResult, settings: Settings,
                      default_language: str) -> ValidatedAnswer:
    """`default_language` is the question's language: it also picks the gate per passage."""
    if gate_closed(retrieval, settings, default_language):
        return ValidatedAnswer(language=default_language, abstained=True, claims=[],
                               followups=[], flags={"evidence_gate": 1, "extractive": 1})
    claims = [ValidatedClaim(type="excerpt", text=b.text, source_ids=[b.sid], quote=b.text,
                             quote_verified=True)
              for b in chosen_passages(retrieval.evidence, settings, default_language)]
    flags = {"extractive": 1}
    if retrieval.best_rerank is None:
        flags["no_reranker"] = 1
    return ValidatedAnswer(language=default_language, abstained=False, claims=claims,
                           followups=[], flags=flags)
