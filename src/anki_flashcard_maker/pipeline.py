"""Text → filtered, deduplicated lemma candidates (one per future note)."""

from __future__ import annotations

from dataclasses import dataclass, field

from anki_flashcard_maker.lemmatize import LemmaOption, Lemmatizer
from anki_flashcard_maker.stopwords import is_stopword
from anki_flashcard_maker.tokenize import extract_words


@dataclass(slots=True)
class Occurrence:
    surface: str
    sentence: str


@dataclass(slots=True)
class LemmaEntry:
    """One future note. `key` is the lemma, or for an ambiguous word the sorted
    lemma options joined by '|' (docs/decisions.md D5)."""

    key: str
    options: tuple[LemmaOption, ...]
    occurrences: list[Occurrence] = field(default_factory=list)

    @property
    def ambiguous(self) -> bool:
        return len({o.lemma for o in self.options}) > 1

    @property
    def count(self) -> int:
        return len(self.occurrences)

    @property
    def surface_forms(self) -> list[str]:
        return list(dict.fromkeys(o.surface.lower() for o in self.occurrences))


def extract_lemmas(
    text: str,
    lemmatizer: Lemmatizer | None = None,
    *,
    keep_stopwords: bool = False,
    keep_names: bool = False,
) -> list[LemmaEntry]:
    """Return one entry per distinct lemma key, in order of first appearance."""
    lem = lemmatizer or Lemmatizer()
    entries: dict[str, LemmaEntry] = {}
    for token in extract_words(text):
        cand = lem.parse(token.surface)
        if not cand.options:
            continue
        if cand.is_person_name and not keep_names:
            continue
        if not keep_stopwords and all(is_stopword(lemma) for lemma in cand.lemmas):
            continue
        key = "|".join(sorted(cand.lemmas))
        entry = entries.setdefault(key, LemmaEntry(key=key, options=cand.options))
        entry.occurrences.append(Occurrence(surface=token.surface, sentence=token.sentence))
    return list(entries.values())
