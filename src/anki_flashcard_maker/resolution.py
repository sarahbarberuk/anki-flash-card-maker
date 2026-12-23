"""Choose one lemma for every occurrence of a word (docs/decisions.md D32).

An unambiguous word has one lemma. An ambiguous occurrence takes the lemma the AI chose
from its sentence, or, when there is no AI choice, pymorphy3's top-scored reading (D24).
This module has no AI imports: the choices are passed in.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from anki_flashcard_maker.lemmatize import LemmaOption
from anki_flashcard_maker.pipeline import LemmaEntry, Occurrence

How = Literal["single", "ai", "top"]

# An ambiguous occurrence is identified by its surface form and its sentence.
OccurrenceKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ResolvedOccurrence:
    option: LemmaOption
    occurrence: Occurrence
    how: How

    @property
    def lemma(self) -> str:
        return self.option.lemma


def occurrence_key(occurrence: Occurrence) -> OccurrenceKey:
    return (occurrence.surface.lower(), occurrence.sentence)


def resolve_occurrences(
    lemma_entries: Iterable[LemmaEntry], choices: Mapping[OccurrenceKey, str] | None = None
) -> list[ResolvedOccurrence]:
    """One resolved occurrence per occurrence, in text order within each entry."""
    chosen = choices or {}
    resolved: list[ResolvedOccurrence] = []
    for le in lemma_entries:
        for occ in le.occurrences:
            if not le.ambiguous:
                resolved.append(ResolvedOccurrence(le.options[0], occ, "single"))
                continue
            lemma = chosen.get(occurrence_key(occ))
            option = next((o for o in le.options if o.lemma == lemma), None)
            if option is None:
                resolved.append(ResolvedOccurrence(le.options[0], occ, "top"))
            else:
                resolved.append(ResolvedOccurrence(option, occ, "ai"))
    return resolved
