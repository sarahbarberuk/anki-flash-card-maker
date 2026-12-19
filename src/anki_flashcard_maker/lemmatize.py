"""Find base forms (lemmas) with pymorphy3, keeping every distinct option.

Ambiguity is not resolved here; see docs/decisions.md D4.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymorphy3


@dataclass(frozen=True, slots=True)
class LemmaOption:
    lemma: str
    pos: str | None
    score: float
    """Sum of pymorphy3 scores of all parses giving this lemma and POS."""


@dataclass(frozen=True, slots=True)
class LemmaCandidate:
    surface: str
    options: tuple[LemmaOption, ...]
    """Distinct (lemma, POS) options, highest score first."""

    @property
    def lemmas(self) -> frozenset[str]:
        return frozenset(o.lemma for o in self.options)

    @property
    def ambiguous(self) -> bool:
        """True when the parses give more than one distinct lemma."""
        return len(self.lemmas) > 1


class Lemmatizer:
    def __init__(self) -> None:
        self._morph = pymorphy3.MorphAnalyzer()

    def parse(self, word: str) -> LemmaCandidate:
        scores: dict[tuple[str, str | None], float] = {}
        for p in self._morph.parse(word.lower()):
            key = (str(p.normal_form), p.tag.POS)
            scores[key] = scores.get(key, 0.0) + float(p.score)
        options = tuple(
            LemmaOption(lemma=lemma, pos=pos, score=score)
            for (lemma, pos), score in sorted(scores.items(), key=lambda kv: -kv[1])
        )
        return LemmaCandidate(surface=word, options=options)
