from __future__ import annotations

from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.stopwords import is_stopword

TEXT = "Мы стали делать замок, и он стал идти. Они делали замки."


def test_order_stopwords_and_ambiguity(lemmatizer: Lemmatizer) -> None:
    keys = [e.key for e in extract_lemmas(TEXT, lemmatizer)]
    assert keys == ["сталь|стать", "делать", "замок|замокнуть", "стать", "идти", "замок"]


def test_ambiguous_stali_not_merged_with_stat(lemmatizer: Lemmatizer) -> None:
    by_key = {e.key: e for e in extract_lemmas(TEXT, lemmatizer)}
    assert by_key["сталь|стать"].ambiguous
    assert not by_key["стать"].ambiguous
    assert by_key["стать"].surface_forms == ["стал"]


def test_dedupe_keeps_forms_and_sentences(lemmatizer: Lemmatizer) -> None:
    by_key = {e.key: e for e in extract_lemmas(TEXT, lemmatizer)}
    delat = by_key["делать"]
    assert delat.count == 2
    assert delat.surface_forms == ["делать", "делали"]
    assert delat.occurrences[1].sentence == "Они делали замки."


def test_keep_stopwords(lemmatizer: Lemmatizer) -> None:
    keys = [e.key for e in extract_lemmas("Мы и он", lemmatizer, keep_stopwords=True)]
    assert keys == ["мы", "и", "он"]


def test_stopwords_match_lemmas() -> None:
    assert is_stopword("Всё")
    assert is_stopword("весь")
    assert not is_stopword("делать")


def test_person_names_are_dropped_by_default(lemmatizer: Lemmatizer) -> None:
    text = "Дональд Трамп и Эпштейн обсудили конгресс в США."
    keys = [e.key for e in extract_lemmas(text, lemmatizer)]
    assert keys == ["обсудить", "конгресс", "сша"]


def test_keep_names_keeps_them(lemmatizer: Lemmatizer) -> None:
    keys = [e.key for e in extract_lemmas("Дональд Трамп", lemmatizer, keep_names=True)]
    assert keys == ["дональд", "трамп"]
