from __future__ import annotations

import pytest

from anki_flashcard_maker.lemmatize import Lemmatizer


def test_stali_is_ambiguous_between_stat_and_stal(lemmatizer: Lemmatizer) -> None:
    cand = lemmatizer.parse("стали")
    assert cand.ambiguous
    assert cand.lemmas == {"стать", "сталь"}
    assert cand.options[0].lemma == "стать"  # highest score first, but not chosen


@pytest.mark.parametrize("word", ["делать", "идти", "использовать"])
def test_infinitives_are_their_own_lemma(lemmatizer: Lemmatizer, word: str) -> None:
    cand = lemmatizer.parse(word)
    assert not cand.ambiguous
    assert cand.lemmas == {word}


def test_zamok_includes_rare_zamoknut_parse(lemmatizer: Lemmatizer) -> None:
    # pymorphy3 also reads замок as the past tense of замокнуть; kept for the LLM (D4, D13).
    cand = lemmatizer.parse("замок")
    assert cand.ambiguous
    assert cand.lemmas == {"замок", "замокнуть"}
    assert cand.options[0].lemma == "замок"


def test_same_lemma_parses_are_merged(lemmatizer: Lemmatizer) -> None:
    # использовать has two parses (impf and pf) with the same lemma and POS.
    cand = lemmatizer.parse("использовать")
    assert len(cand.options) == 1
    assert cand.options[0].score == pytest.approx(1.0)


def test_irregular_form_maps_to_lemma(lemmatizer: Lemmatizer) -> None:
    assert lemmatizer.parse("шёл").lemmas == {"идти"}


def test_capitalised_input(lemmatizer: Lemmatizer) -> None:
    assert lemmatizer.parse("Делать").lemmas == {"делать"}


@pytest.mark.parametrize("word", ["Дональд", "Трамп", "Эпштейн", "Тодд", "Бланш", "Иванович"])
def test_people_names_are_flagged(lemmatizer: Lemmatizer, word: str) -> None:
    assert lemmatizer.parse(word).is_person_name


@pytest.mark.parametrize("word", ["США", "ФБР", "конгресс", "Москва", "стали", "замок"])
def test_abbreviations_places_and_ordinary_words_are_not_flagged(
    lemmatizer: Lemmatizer, word: str
) -> None:
    assert not lemmatizer.parse(word).is_person_name


def test_tied_top_parses_count(lemmatizer: Lemmatizer) -> None:
    # Тодд has 15 parses tied at the top score; only some are Name, and the first is not.
    cand = lemmatizer.parse("Тодд")
    assert cand.is_person_name
