"""Ambiguity resolution and example sentences end to end, with a fake backend."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_ai import FakeBackend, Item, echo_lemma

from anki_flashcard_maker.ai.batch import CallBudget
from anki_flashcard_maker.ai.cache import AICache
from anki_flashcard_maker.ai.deck import AIReport, FilterFlags, dry_run_text, make_notes_with_ai
from anki_flashcard_maker.ai.examples import (
    example_item,
    example_task,
    form_for,
    make_validator,
)
from anki_flashcard_maker.ai.prompts import EXAMPLE_SYSTEM, RESOLVE_SYSTEM
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB


@pytest.fixture
def db(db_path: Path) -> Iterator[WiktionaryDB]:
    with WiktionaryDB(db_path) as handle:
        yield handle


@pytest.fixture
def cache(tmp_path: Path) -> Iterator[AICache]:
    with AICache(tmp_path / "ai.sqlite") as c:
        yield c


def steel_or_become(system: str, items: list[Item]) -> list[Item]:
    if system != RESOLVE_SYSTEM:
        return echo_lemma(system, items)
    return [
        {"id": it["id"], "lemma": "сталь" if "нож" in it["sentence"].lower() else "стать"}
        for it in items
    ]


def run(
    text: str,
    lemmatizer: Lemmatizer,
    db: WiktionaryDB,
    cache: AICache,
    backend: FakeBackend,
    max_calls: int = 10,
) -> tuple[dict[str, NoteData], list[str], AIReport]:
    lemmas = extract_lemmas(text, lemmatizer)
    notes, skipped, report = make_notes_with_ai(
        lemmas, db, backend, cache, CallBudget(max_calls), lemmatizer, FilterFlags()
    )
    return {n.lemma: n for n in notes}, skipped, report


def test_resolves_each_sentence_separately(
    lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache
) -> None:
    backend = FakeBackend(steel_or_become)
    notes, _, report = run("Мы стали друзьями. Нож из стали.", lemmatizer, db, cache, backend)
    assert set(notes) >= {"стать", "сталь"}
    for lemma in ("стать", "сталь"):
        assert notes[lemma].ai_resolved and not notes[lemma].ambiguous
    system, items = backend.calls[0]
    assert system == RESOLVE_SYSTEM
    stali = [it for it in items if it["word"] == "стали"]
    assert [it["sentence"] for it in stali] == ["Мы стали друзьями.", "Нож из стали."]
    options = {o["lemma"]: o for o in stali[0]["options"]}
    assert options["сталь"]["meaning"] == "steel"
    assert len(backend.calls) == 2  # one resolution call (стали ×2, из), one example call
    assert report.resolve_items == 3


def test_invalid_choice_falls_back_to_top_reading(
    lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache
) -> None:
    def wrong(system: str, items: list[Item]) -> list[Item]:
        if system != RESOLVE_SYSTEM:
            return echo_lemma(system, items)
        return [{"id": it["id"], "lemma": "кошка"} for it in items]

    notes, _, report = run("Нож из стали.", lemmatizer, db, cache, FakeBackend(wrong))
    assert notes["стать"].ambiguous and not notes["стать"].ai_resolved
    assert report.resolve_failed == 2  # стали and из


def test_chosen_stopword_is_dropped(
    lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache
) -> None:
    # для: the AI choosing the stopword reading drops the word.
    def pick_dlya(system: str, items: list[Item]) -> list[Item]:
        if system != RESOLVE_SYSTEM:
            return echo_lemma(system, items)
        return [{"id": it["id"], "lemma": "для"} for it in items]

    notes, skipped, _ = run("Это для нас.", lemmatizer, db, cache, FakeBackend(pick_dlya))
    assert "для" not in notes and "для" not in skipped


def test_every_note_gets_an_ai_example_and_reruns_are_free(
    lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache
) -> None:
    backend = FakeBackend(steel_or_become)
    # находить has a Wiktionary example; it is still asked for an AI one (D33).
    notes, _, report = run("Он находит. Мы делаем.", lemmatizer, db, cache, backend)
    assert set(notes) == {"находить", "делать"}
    example = notes["находить"].example
    assert example is not None
    assert example.ru == "Я хочу находить это сегодня утром."
    assert notes["делать"].example is not None
    assert report.calls == 1  # no ambiguous words: only the example call
    assert report.examples_added == 2
    again = FakeBackend(steel_or_become)
    notes2, _, report2 = run("Он находит. Мы делаем.", lemmatizer, db, cache, again)
    assert again.calls == [] and report2.calls == 0 and report2.hits == 2
    assert notes2["находить"].example == example


def test_rejected_example_is_retried_then_reported(
    lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache
) -> None:
    def partner(system: str, items: list[Item]) -> list[Item]:
        # Always writes the aspect partner instead of найти.
        return [{"id": it["id"], "ru": "Я часто находил ключи дома.", "en": "x"} for it in items]

    backend = FakeBackend(partner)
    notes, _, report = run("Он найти.", lemmatizer, db, cache, backend)
    assert len(backend.calls) == 2  # first try and one retry
    assert notes["найти"].example is None
    assert report.examples_rejected == [("найти", "does not use the lemma")]


def test_cap_leaves_examples_out(lemmatizer: Lemmatizer, db: WiktionaryDB, cache: AICache) -> None:
    backend = FakeBackend(steel_or_become)
    notes, _, report = run("Нож из стали.", lemmatizer, db, cache, backend, max_calls=1)
    assert len(backend.calls) == 1  # resolution only
    assert notes["сталь"].example is None
    assert "сталь" in report.examples_capped


def test_validator(lemmatizer: Lemmatizer) -> None:
    validate = make_validator(lemmatizer)
    item = {"lemma": "найти", "pos": "verb", "aspect": "pf", "meaning": "find", "form": "lemma"}
    ok = validate(item, {"ru": "Я наконец нашёл\u0301 свои ключи.", "en": " I found my keys. "})
    assert ok == {"ru": "Я наконец нашёл свои ключи.", "en": "I found my keys."}  # stress removed
    assert validate(item, {"ru": "Я нашёл ключи.", "en": "x"}) == "3 words, not 5–12"
    long = "Я " + "очень " * 11 + "быстро нашёл ключи."
    assert validate(item, {"ru": long, "en": "x"}) == "15 words, not 5–12"
    assert validate(item, {"ru": "Я часто находил ключи дома.", "en": "x"}) == (
        "does not use the lemma"
    )
    assert validate(item, {"ru": "Я наконец нашёл свои ключи.", "en": " "}) == "no translation"


def test_example_items_and_prompt(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    entries = tuple(db.lookup("найти"))
    item = example_item(NoteData("найти", entries))
    assert item["lemma"] == "найти"
    assert item["pos"] == "verb"
    assert item["aspect"] == "pf"
    assert item["form"] == form_for("найти")
    assert "aspect partner" in EXAMPLE_SYSTEM
    assert "never находить" in EXAMPLE_SYSTEM
    assert "stress marks" in EXAMPLE_SYSTEM
    assert example_task(lemmatizer).retries == 1


def test_form_mix_is_deterministic() -> None:
    words = ["дом", "кот", "стол", "идти", "найти", "сталь", "замок", "знать", "пять", "ёж"]
    forms = [form_for(w) for w in words]
    assert forms == [form_for(w) for w in words]
    assert set(forms) == {"lemma", "inflected"}


def test_dry_run_sends_nothing(lemmatizer: Lemmatizer, db: WiktionaryDB, tmp_path: Path) -> None:
    lemmas = extract_lemmas("Нож из стали. Он находит замок.", lemmatizer)
    path = tmp_path / "missing.sqlite"
    with AICache(path, readonly=True) as cache:
        text, _ = dry_run_text(lemmas, db, cache, "fake-model", 10, lemmatizer, FilterFlags())
    assert not path.exists()
    assert "Model: fake-model" in text
    assert "Ambiguous occurrences: 3 (0 cached), 1 call(s)." in text  # стали, из, замок
    assert "assumes the top reading" in text
    assert RESOLVE_SYSTEM in text and EXAMPLE_SYSTEM in text
    assert '"sentence": "Нож из стали."' in text
