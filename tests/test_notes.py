from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.notes import NoteData, build_notes, headword, render_fields
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Entry


@pytest.fixture
def db(db_path: Path) -> Iterator[WiktionaryDB]:
    with WiktionaryDB(db_path) as handle:
        yield handle


def notes_for(
    text: str, lemmatizer: Lemmatizer, db: WiktionaryDB
) -> tuple[dict[str, NoteData], list[str]]:
    notes, skipped = build_notes(extract_lemmas(text, lemmatizer), db)
    return {n.lemma: n for n in notes}, skipped


def test_ambiguous_takes_top_reading_and_is_tagged(
    lemmatizer: Lemmatizer, db: WiktionaryDB
) -> None:
    notes, _ = notes_for("Мы стали делать.", lemmatizer, db)
    assert notes["стать"].ambiguous
    assert "сталь" not in notes
    assert not notes["делать"].ambiguous


def test_ambiguous_merges_with_same_lemma(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Мы стали учителями. Он хочет стать врачом.", lemmatizer, db)
    note = notes["стать"]
    assert note.ambiguous
    assert note.forms_seen == ["стали", "стать"]
    assert note.occurrences[0].sentence == "Мы стали учителями."


def test_homographs_share_one_note(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Это замок.", lemmatizer, db)
    fields = render_fields(notes["замок"])
    assert fields["Lemma"] == "за́мок / замо́к"
    assert "castle" in fields["Glosses"]
    assert "lock" in fields["Glosses"]
    assert fields["PartOfSpeech"] == ""  # named in each entry's heading instead


def test_monosyllable_does_not_repeat_on_front(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Я знаю.", lemmatizer, db)
    assert render_fields(notes["знать"])["Lemma"] == "зна́ть"


def test_structured_etymology_fields(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Пять.", lemmatizer, db)
    fields = render_fields(notes["пять"])
    assert "English <i>five</i>" in fields["Cognates"]
    assert "French <i>cinq</i>" in fields["Cognates"]
    assert "Proto-Slavic" in fields["Ancestor"]
    assert "(root)" in fields["PIE"]
    assert fields["Etymology"]


def test_missing_fields_are_empty(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, _ = notes_for("Мы делать.", lemmatizer, db)
    fields = render_fields(notes["делать"])
    assert fields["PartOfSpeech"] == "verb, impf"
    assert "сде́лать" in fields["AspectPartners"]
    assert fields["Cognates"] == ""
    assert fields["PIE"] == ""
    assert fields["Sentence"] == "Мы <b>делать</b>."


def test_words_without_entry_are_skipped(lemmatizer: Lemmatizer, db: WiktionaryDB) -> None:
    notes, skipped = notes_for("Кошка идёт.", lemmatizer, db)
    assert skipped == ["кошка"]
    assert list(notes) == ["идти"]


def test_stopword_after_choosing_reading_is_dropped(
    lemmatizer: Lemmatizer, db: WiktionaryDB
) -> None:
    # для is ambiguous (also длить) so the lemmas filter keeps it; its top reading is a stopword.
    assert any(le.ambiguous for le in extract_lemmas("для", lemmatizer))
    notes, skipped = notes_for("для", lemmatizer, db)
    assert notes == {}
    assert skipped == []


def test_html_is_escaped() -> None:
    entry = Entry(
        word="тест",
        stressed="те́ст",
        pos="noun",
        etymology_number=None,
        etymology_text="From <b>x</b> & y",
        aspect=None,
        glosses=("a <test>",),
    )
    fields = render_fields(NoteData("тест", (entry,)))
    assert fields["Glosses"] == "<ol><li>a &lt;test&gt;</li></ol>"
    assert fields["Etymology"] == "From &lt;b&gt;x&lt;/b&gt; &amp; y"
    assert fields["Sentence"] == ""


def test_headword_keeps_distinct_marked_forms() -> None:
    def e(stressed: str) -> Entry:
        return Entry("w", stressed, "noun", None, None, None, ())

    assert headword([e("ста́ть"), e("стать")]) == "ста́ть"
    assert headword([e("пять")]) == "пять"
    assert headword([e("за́мок"), e("замо́к"), e("за́мок")]) == "за́мок / замо́к"
