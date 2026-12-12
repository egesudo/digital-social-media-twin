"""Deterministic, server-side validation of the model's structured answer.

The model is asked to follow the rules; this module *enforces* them, so a mistake in
generation can never reach the user as a fabricated quote or a fake citation:

  unknown source id                → removed from the claim                ("unknown_source")
  direct/interpretation, no source → claim removed                         ("unsupported_claim")
  direct, quote not found in cited → downgraded to interpretation,
  excerpt (fuzzy ≥ 0.85)             quote dropped                          ("quote_unverified")
  general claim with sources       → sources removed                       ("general_with_sources")
  general claim, persona forbids   → claim removed                         ("general_not_allowed")
  abstain=true                     → direct/interpretation claims removed
  no sourced claims left           → answer marked abstained

Every action is recorded in `flags` — these counts feed the Phase 5 evaluation
(citation accuracy, hallucination rate).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from ..errors import AppError, ErrorCode
from .retrieval import EvidenceBlock
from .text import fold

# Fuzzy quote matching: at most one differing word per this many quote words (min. 1),
# and a differing word may only be a same-length, single-character substitution.
QUOTE_WORDS_PER_TYPO = 6
MAX_FOLLOWUPS = 3
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)

ABSTAIN_TEXT = {
    "tr": "Bu konuyu buraya eklenmiş videolarımda ele almamışım, o yüzden ne düşündüğümü "
          "söyleyemem.",
    "en": "I haven't talked about this in the videos indexed here, so I can't tell you what "
          "I think about it.",
}


class _Claim(BaseModel):
    type: str
    text: str
    source_ids: list[str]
    quote: str


class _Answer(BaseModel):
    answer_language: str
    abstain: bool
    claims: list[_Claim]
    followups: list[str]


@dataclass
class ValidatedClaim:
    type: str               # direct | interpretation | general
    text: str
    source_ids: list[str]
    quote: str = ""
    quote_verified: bool = False

    def to_dict(self) -> dict:
        return {"type": self.type, "text": self.text, "source_ids": self.source_ids,
                "quote": self.quote, "quote_verified": self.quote_verified}


@dataclass
class ValidatedAnswer:
    language: str
    abstained: bool
    claims: list[ValidatedClaim]
    followups: list[str]
    flags: dict[str, int] = field(default_factory=dict)

    @property
    def text(self) -> str:
        parts = [c.text.strip() for c in self.claims]
        if self.abstained:
            parts.insert(0, ABSTAIN_TEXT.get(self.language, ABSTAIN_TEXT["en"]))
        return " ".join(p for p in parts if p)

    def to_dict(self) -> dict:
        return {"language": self.language, "abstained": self.abstained,
                "claims": [c.to_dict() for c in self.claims], "followups": self.followups,
                "flags": self.flags}


def _norm_words(text: str) -> list[str]:
    return _PUNCT_RE.sub(" ", fold(text)).split()


def _is_typo(a: str, b: str) -> bool:
    """Same length and exactly one substituted character (auto-caption mishearing).

    Insertions/deletions are deliberately NOT tolerated: Turkish negation is an affix
    ("bitirecek" vs "bitirmeyecek", "geliyor" vs "gelmiyor") and English has "can"/"cant",
    so allowing them would let a quote with flipped polarity pass as verbatim."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def verify_quote(quote: str, sources: list[str]) -> bool:
    """True if `quote` appears verbatim (or with a mis-heard letter) in one of the sources.

    Exact match after folding case/diacritics/punctuation first; otherwise a same-length
    word window may differ in at most len(quote)//QUOTE_WORDS_PER_TYPO words (min. 1),
    each by a single-character substitution. Anything looser is treated as a paraphrase,
    and the caller downgrades the claim to an interpretation."""
    q = _norm_words(quote)
    if len(q) < 2:
        return False
    q_str = " ".join(q)
    allowed = max(1, len(q) // QUOTE_WORDS_PER_TYPO)
    for src in sources:
        words = _norm_words(src)
        if f" {q_str} " in f" {' '.join(words)} ":
            return True
        if len(q) < 4:  # too short for fuzzy matching to mean anything
            continue
        for i in range(0, len(words) - len(q) + 1):
            diffs = [(a, b) for a, b in zip(q, words[i:i + len(q)]) if a != b]
            if len(diffs) <= allowed and all(_is_typo(a, b) for a, b in diffs):
                return True
    return False


def validate_answer(raw: dict, evidence: list[EvidenceBlock], *, allow_general: bool,
                    default_language: str = "en") -> ValidatedAnswer:
    try:
        ans = _Answer.model_validate(raw)
    except ValidationError as exc:
        raise AppError(ErrorCode.LLM_BAD_OUTPUT, f"Answer did not match schema: {exc.errors()[:3]}",
                       http_status=502) from exc

    by_sid = {b.sid: b for b in evidence}
    flags: dict[str, int] = {}

    def flag(name: str) -> None:
        flags[name] = flags.get(name, 0) + 1

    claims: list[ValidatedClaim] = []
    for c in ans.claims:
        ctype = c.type if c.type in ("direct", "interpretation", "general") else "interpretation"
        text = c.text.strip()
        if not text:
            continue
        ids = list(dict.fromkeys(c.source_ids))
        valid = [i for i in ids if i in by_sid]
        if len(valid) < len(ids):
            flag("unknown_source")

        if ctype == "general":
            if not allow_general:
                flag("general_not_allowed")
                continue
            if valid:
                flag("general_with_sources")
            claims.append(ValidatedClaim("general", text, []))
            continue

        if ans.abstain:
            flag("sourced_claim_while_abstaining")
            continue
        if not valid:
            flag("unsupported_claim")
            continue

        if ctype == "direct":
            if c.quote.strip() and verify_quote(c.quote, [by_sid[i].text for i in valid]):
                claims.append(ValidatedClaim("direct", text, valid, c.quote.strip(), True))
                continue
            flag("quote_unverified")
            ctype = "interpretation"
        claims.append(ValidatedClaim(ctype, text, valid))

    sourced = [c for c in claims if c.type != "general"]
    language = ans.answer_language if ans.answer_language in ABSTAIN_TEXT else default_language
    followups = []
    for f in ans.followups:
        f = f.strip()
        if f and f not in followups:
            followups.append(f)
    return ValidatedAnswer(language=language, abstained=ans.abstain or not sourced,
                           claims=claims, followups=followups[:MAX_FOLLOWUPS], flags=flags)
