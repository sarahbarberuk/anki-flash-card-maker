from __future__ import annotations

from anki_flashcard_maker.normalize import lookup_key, strip_stress
from anki_flashcard_maker.tokenize import extract_words


def words(text: str) -> list[str]:
    return [t.surface for t in extract_words(text)]


def test_strip_stress() -> None:
    assert strip_stress("за́мок") == "замок"
    assert strip_stress("замо́к") == "замок"


def test_lookup_key_ignores_case_stress_and_yo() -> None:
    assert lookup_key("Всё") == lookup_key("все") == "все"
    assert lookup_key("За́мок") == "замок"


def test_hyphenated_words_stay_whole() -> None:
    assert words("Кто-то говорит по-русски.") == ["Кто-то", "говорит", "по-русски"]


def test_stress_marks_in_input_are_removed() -> None:
    assert words("Это за́мок.") == ["Это", "замок"]


def test_yo_is_kept() -> None:
    assert words("Он шёл домой.") == ["Он", "шёл", "домой"]


def test_latin_and_numbers_are_ignored() -> None:
    assert words("В 2024 году I used Anki и Python.") == ["В", "году", "и"]


def test_tokens_carry_their_sentence() -> None:
    tokens = extract_words("Мы стали друзьями. Это замок!")
    assert tokens[1].sentence == "Мы стали друзьями."
    assert tokens[-1].sentence == "Это замок!"
