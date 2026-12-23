from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

from anki_flashcard_maker.apkg import BACK, FRONT, MODEL_ID, deck_id, note_guid, write_apkg
from anki_flashcard_maker.notes import FIELDS, CardExample, NoteData
from anki_flashcard_maker.wiktionary.models import Entry


def _note(
    lemma: str, stressed: str, *, ambiguous: bool = False, ai_resolved: bool = False
) -> NoteData:
    entry = Entry(lemma, stressed, "noun", None, None, None, ("a gloss",))
    return NoteData(lemma, (entry,), ambiguous=ambiguous, ai_resolved=ai_resolved)


def _read_notes(apkg: Path, tmp_path: Path) -> list[tuple[str, str, str]]:
    with zipfile.ZipFile(apkg) as z:
        z.extract("collection.anki2", tmp_path)
    con = sqlite3.connect(tmp_path / "collection.anki2")
    try:
        return [
            (str(g), str(f), str(t))
            for g, f, t in con.execute("SELECT guid, flds, tags FROM notes")
        ]
    finally:
        con.close()


def test_write_apkg(tmp_path: Path) -> None:
    out = tmp_path / "deck.apkg"
    five = _note("пять", "пять", ai_resolved=True)
    five.example = CardExample("Мне пять лет.", "I am five.")
    notes = [_note("замок", "за́мок", ambiguous=True), five, _note("дом", "до́м")]
    assert write_apkg(notes, out, "Russian") == 3
    rows = sorted(_read_notes(out, tmp_path), key=lambda r: r[1])
    assert [r[1].split("\x1f")[0] for r in rows] == ["до́м", "за́мок", "пять"]
    assert rows[0][2].strip() == ""
    assert rows[1][2].split() == ["ambiguous"]
    assert rows[2][2].split() == ["ai-resolved-ambiguity"]
    assert rows[1][0] == note_guid("замок")
    fields = dict(zip(FIELDS, rows[2][1].split("\x1f"), strict=True))
    assert fields["Example"] == "Мне пять лет."
    assert fields["ExampleSource"] == "ai"
    assert fields["WordAudio"] == fields["SentenceAudio"] == ""


def test_note_type_v3_has_no_ai_label() -> None:
    assert MODEL_ID == 1_734_598_203
    assert FIELDS[-3:] == ("ExampleSource", "WordAudio", "SentenceAudio")
    for template in (FRONT, BACK):
        assert "AI" not in template
        assert "ExampleSource" not in template


def test_ids_are_stable() -> None:
    assert note_guid("замок") == note_guid("замок")
    assert note_guid("замок") != note_guid("пять")
    assert deck_id("Russian") == deck_id("Russian")
    assert deck_id("Russian") != deck_id("Other")
    assert 1 << 31 <= deck_id("Russian") < 1 << 32
