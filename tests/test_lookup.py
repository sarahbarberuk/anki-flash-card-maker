from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from anki_flashcard_maker.wiktionary.load import build_db, iter_entries
from anki_flashcard_maker.wiktionary.lookup import OutdatedDatabaseError, WiktionaryDB
from anki_flashcard_maker.wiktionary.models import Ancestor, AspectPartner, Cognate, PieForm

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[WiktionaryDB]:
    path = tmp_path_factory.mktemp("db") / "ru.sqlite"
    build_db(FIXTURE, path)
    with WiktionaryDB(path) as handle:
        yield handle


def test_stress_and_case_do_not_matter(db: WiktionaryDB) -> None:
    plain = db.lookup("замок")
    assert len(plain) == 2
    assert db.lookup("за́мок") == plain
    assert db.lookup("замо́к") == plain
    assert db.lookup("ЗАМОК") == plain


def test_yo_and_ye_match(db: WiktionaryDB) -> None:
    entries = db.lookup("ёж")
    assert entries
    assert db.lookup("еж") == entries
    assert db.lookup("Ёж") == entries
    assert entries[0].word == "ёж"  # the display form keeps ё


def test_homographs_come_back_as_separate_entries(db: WiktionaryDB) -> None:
    castle, lock = db.lookup("замок")
    assert {castle.stressed, lock.stressed} == {"за́мок", "замо́к"}
    assert castle.etymology_text != lock.etymology_text


def test_unknown_word_returns_empty_list(db: WiktionaryDB) -> None:
    assert db.lookup("нетакогослова") == []


def test_lookup_returns_the_same_entries_as_the_parser(db: WiktionaryDB) -> None:
    expected = [e for e in iter_entries(FIXTURE) if e.word == "знать"]
    assert db.lookup("знать") == expected


def test_lookup_returns_partners_cognates_pie_and_ancestor(db: WiktionaryDB) -> None:
    (delat,) = db.lookup("делать")
    assert delat.aspect_partners == (AspectPartner("сде́лать", "perfective"),)
    assert delat.ancestor == Ancestor("sla-pro", "*dělati")
    verb = next(e for e in db.lookup("знать") if e.pos == "verb")
    assert verb.cognates == (Cognate("en", "know"), Cognate("de", "kennen"))
    assert verb.pie_forms == (PieForm("*ǵneh₃-", "root"), PieForm("*ǵnéh₃t", "chain"))
    (pyat,) = db.lookup("пять")
    assert {c.lang for c in pyat.cognates} == {"en", "de", "fr"}


def test_missing_database_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="build-db"):
        WiktionaryDB(tmp_path / "nope.sqlite")


def test_database_is_opened_read_only(db: WiktionaryDB) -> None:
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        db._con.execute("DELETE FROM entry")


def test_lookup_round_trips_new_fields(db: WiktionaryDB) -> None:
    for word in ("находить", "найти", "ходить", "на-"):
        assert db.lookup(word) == [e for e in iter_entries(FIXTURE) if e.word == word]
    (verb,) = db.lookup("находить")
    assert verb.components == ("на-", "ходи́ть")
    assert verb.present_forms is not None
    assert verb.raw_glosses[1] == "(figuratively) to think, to consider"


def test_database_without_pronunciations_is_outdated(db_path: Path, tmp_path: Path) -> None:
    import shutil
    import sqlite3

    old = tmp_path / "old.sqlite"
    shutil.copy(db_path, old)
    con = sqlite3.connect(old)
    con.execute("DROP TABLE pronunciation")
    con.commit()
    con.close()
    with pytest.raises(OutdatedDatabaseError, match="run build-db again"):
        WiktionaryDB(old)
