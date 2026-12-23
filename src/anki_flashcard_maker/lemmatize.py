"""Find base forms (lemmas) with pymorphy3, keeping every distinct option.

Ambiguity is not resolved here; see docs/decisions.md D4.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pymorphy3

PERSON_NAME_TAGS = frozenset({"Name", "Surn", "Patr"})


@dataclass(frozen=True, slots=True)
class LemmaOption:
    lemma: str
    pos: str | None
    score: float
    """Sum of pymorphy3 scores of all parses giving this lemma and POS."""
    is_name: bool = False
    """True when this option's highest-scoring parse is tagged Name, Surn or Patr (D22, D32)."""


@dataclass(frozen=True, slots=True)
class LemmaCandidate:
    surface: str
    options: tuple[LemmaOption, ...]
    """Distinct (lemma, POS) options, highest score first."""
    is_person_name: bool = False
    """True when a top-scoring parse is tagged Name, Surn or Patr (docs/decisions.md D22)."""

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
        best: dict[tuple[str, str | None], tuple[float, bool]] = {}
        parses = self._morph.parse(word.lower())
        for p in parses:
            key = (str(p.normal_form), p.tag.POS)
            score = float(p.score)
            scores[key] = scores.get(key, 0.0) + score
            if key not in best or score > best[key][0]:
                best[key] = (score, bool(PERSON_NAME_TAGS & set(p.tag.grammemes)))
        options = tuple(
            LemmaOption(lemma=lemma, pos=pos, score=score, is_name=best[(lemma, pos)][1])
            for (lemma, pos), score in sorted(scores.items(), key=lambda kv: -kv[1])
        )
        return LemmaCandidate(
            surface=word, options=options, is_person_name=_top_reading_is_name(parses)
        )


def _top_reading_is_name(parses: list[pymorphy3.analyzer.Parse]) -> bool:
    """Whether a top-scoring parse is a first name, surname or patronymic.

    Parses that tie for the top score all count as top readings: Тодд has 15 parses at
    0.067, one of them a Name, so comparing only the first parse would miss it.
    """
    if not parses:
        return False
    best = max(float(p.score) for p in parses)
    return any(
        math.isclose(float(p.score), best, rel_tol=1e-6) and PERSON_NAME_TAGS & set(p.tag.grammemes)
        for p in parses
    )
