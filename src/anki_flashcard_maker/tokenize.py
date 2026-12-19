"""Pull Russian words out of free text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from anki_flashcard_maker.normalize import strip_stress

# Cyrillic letters, optionally joined by inner hyphens (кто-то, по-русски).
_WORD = re.compile(r"[а-яё]+(?:-[а-яё]+)*", re.IGNORECASE)
# Sentence ends: terminal punctuation followed by whitespace.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True, slots=True)
class Token:
    surface: str
    """The word as written (stress marks removed, case preserved)."""
    start: int
    """Character offset in the stress-stripped text."""
    sentence: str
    """The sentence the word appeared in."""


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def extract_words(text: str) -> list[Token]:
    """Return Cyrillic word tokens in order; Latin words and numbers are ignored."""
    clean = strip_stress(text)
    tokens: list[Token] = []
    offset = 0
    for sentence in split_sentences(clean):
        base = clean.index(sentence, offset)
        offset = base + len(sentence)
        tokens.extend(
            Token(surface=m.group(), start=base + m.start(), sentence=sentence)
            for m in _WORD.finditer(sentence)
        )
    return tokens
