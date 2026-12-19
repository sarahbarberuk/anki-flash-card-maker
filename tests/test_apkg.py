from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

from anki_flashcard_maker.apkg import deck_id, note_guid, write_apkg
from anki_flashcard_maker.notes import NoteData
from anki_flashcard_maker.wiktionary.models import Entry


def _note(lemma: str, stressed: str, *, ambiguous: bool = False) -> NoteData:
    entry = Entry(lemma, stressed, "noun", None, None, None, ("a gloss",))
    return NoteData(lemma, (entry,), ambiguous=ambiguous)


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
    notes = [_note("замок", "за́мок", ambiguous=True), _note("пять", "пять")]
    assert write_apkg(notes, out, "Russian") == 2
    rows = sorted(_read_notes(out, tmp_path), key=lambda r: r[1])
    assert [r[1].split("\x1f")[0] for r in rows] == ["за́мок", "пять"]
    assert rows[0][2].split() == ["ambiguous"]
    assert rows[1][2].strip() == ""
    assert rows[0][0] == note_guid("замок")


def test_ids_are_stable() -> None:
    assert note_guid("замок") == note_guid("замок")
    assert note_guid("замок") != note_guid("пять")
    assert deck_id("Russian") == deck_id("Russian")
    assert deck_id("Russian") != deck_id("Other")
    assert 1 << 31 <= deck_id("Russian") < 1 << 32
