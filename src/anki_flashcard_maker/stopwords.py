"""Very common function words that are not worth a flashcard.

Matched against lemmas (pymorphy3 normal forms), so every inflected form is covered.
See docs/decisions.md D6.
"""

from __future__ import annotations

from anki_flashcard_maker.normalize import lookup_key

_WORDS = """
я ты он она оно мы вы они себя
мой твой свой наш ваш его её их
этот тот такой весь всё сам самый
кто что какой который чей
где куда откуда когда как почему зачем
здесь там тут туда сюда так
в во на с со к ко по о об обо от из у за под над при про для до без через между перед
и а но или да ни либо то тоже также зато однако
что чтобы если когда пока хотя потому поэтому ли
не ни же бы вот уже ещё даже только лишь вон ну ведь разве неужели
быть есть это
""".split()

STOPWORDS: frozenset[str] = frozenset(lookup_key(w) for w in _WORDS)


def is_stopword(lemma: str) -> bool:
    return lookup_key(lemma) in STOPWORDS
