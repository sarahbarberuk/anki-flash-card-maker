"""AI-written example sentences, one per note (docs/decisions.md D33).

Each sentence illustrates one stated meaning: the first gloss of the note's first entry.
Whether it should use the dictionary form or an inflected form is fixed per lemma by a hash,
so the mix is stable across runs and cache keys do not change. A sentence is kept only if it
has 5–12 words, uses a form of the note's own lemma (not, say, the aspect partner) and has a
translation. Stress marks are stripped: stress comes only from Wiktionary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel

from anki_flashcard_maker.ai.batch import ResultBatch, TaskSpec
from anki_flashcard_maker.ai.cache import JSON
from anki_flashcard_maker.ai.prompts import EXAMPLE_PROMPT_VERSION, EXAMPLE_SYSTEM
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.normalize import lookup_key, strip_stress
from anki_flashcard_maker.notes import (
    EXAMPLE_MAX_WORDS,
    EXAMPLE_MIN_WORDS,
    CardExample,
    NoteData,
    short_answer,
    shorten_gloss,
    word_count,
)
from anki_flashcard_maker.tokenize import extract_words

Form = Literal["lemma", "inflected"]


class Sentence(BaseModel):
    id: str
    ru: str
    en: str


class Sentences(ResultBatch):
    results: list[Sentence]


def form_for(lemma: str) -> Form:
    """The form to ask for, "lemma" or "inflected", fixed per lemma (about half each)."""
    return "inflected" if hashlib.sha256(lemma.encode()).digest()[0] % 2 else "lemma"


def example_item(note: NoteData) -> JSON:
    first = note.entries[0]
    meaning = shorten_gloss(first.glosses[0]) if first.glosses else short_answer(note.entries)
    item: JSON = {"lemma": note.lemma, "pos": first.pos, "meaning": meaning}
    if first.pos == "verb" and first.aspect:
        item["aspect"] = first.aspect
    item["form"] = form_for(note.lemma)
    return item


def make_validator(lemmatizer: Lemmatizer) -> Callable[[JSON, JSON], JSON | str]:
    def validate(item: JSON, result: JSON) -> JSON | str:
        ru = " ".join(strip_stress(str(result.get("ru", ""))).split())
        en = " ".join(str(result.get("en", "")).split())
        if not en:
            return "no translation"
        words = word_count(ru)
        if not EXAMPLE_MIN_WORDS <= words <= EXAMPLE_MAX_WORDS:
            return f"{words} words, not {EXAMPLE_MIN_WORDS}–{EXAMPLE_MAX_WORDS}"
        target = lookup_key(str(item["lemma"]))
        uses_lemma = any(
            target in {lookup_key(lemma) for lemma in lemmatizer.parse(t.surface).lemmas}
            for t in extract_words(ru)
        )
        if not uses_lemma:
            return "does not use the lemma"
        return {"ru": ru, "en": en}

    return validate


def example_task(lemmatizer: Lemmatizer) -> TaskSpec:
    return TaskSpec(
        name="example",
        prompt_version=EXAMPLE_PROMPT_VERSION,
        system=EXAMPLE_SYSTEM,
        schema=Sentences,
        validate=make_validator(lemmatizer),
        retries=1,
    )


def example_items(notes: Sequence[NoteData]) -> list[JSON]:
    """One item for every note (D33: Wiktionary examples are not used on cards)."""
    return [example_item(n) for n in notes]


def to_card_example(result: JSON) -> CardExample:
    return CardExample(ru=str(result["ru"]), en=str(result["en"]))
