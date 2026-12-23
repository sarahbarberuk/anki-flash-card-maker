"""Re-imports into a real Anki collection, using Anki's own importer.

Anki's library is large, so it is not a project dependency and this file is skipped without it:

    uv run --with anki pytest tests/test_reimport.py
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fake_ai import FakeBackend, echo_lemma
from fake_tts import FakeTTS

from anki_flashcard_maker.apkg import MODEL_ID
from anki_flashcard_maker.cli import main

pytest.importorskip("anki", reason="run with: uv run --with anki pytest tests/test_reimport.py")

from anki.collection import (
    Collection,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
)

TEXT = "Он находит замок. Мы делаем пять."
CARD_COLUMNS = "id, nid, did, type, queue, due, ivl, factor, reps, lapses, data"
START = 1_760_000_000


@pytest.fixture
def col(tmp_path: Path) -> Iterator[Any]:
    collection = Collection(str(tmp_path / "collection.anki2"))
    yield collection
    collection.close()


def _deck(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path, build: int, *extra: str
) -> Path:
    """Build a deck as if `build` minutes after the first one."""
    monkeypatch.setattr("genanki.package.time", SimpleNamespace(time=lambda: START + 60 * build))
    text = tmp_path / "t.txt"
    text.write_text(TEXT, encoding="utf-8")
    out = tmp_path / f"deck{build}.apkg"
    args = ["deck", str(text), "-o", str(out), "--db", str(db_path)]
    args += ["--ai-cache", str(tmp_path / "ai.sqlite")]
    args += ["--audio-cache", str(tmp_path / "audio"), *extra]
    assert main(args, ai_backend=FakeBackend(echo_lemma), tts_backend=FakeTTS()) == 0
    return out


def _import(col: Any, apkg: Path) -> Any:
    """Import with the options Anki's dialog starts with."""
    options = ImportAnkiPackageOptions(with_scheduling=False, with_deck_configs=False)
    request = ImportAnkiPackageRequest(package_path=str(apkg), options=options)
    return col.import_anki_package(request).log


def _study(col: Any) -> None:
    """Answer two cards Easy, so they are in review, and leave the rest new."""
    col.decks.select(col.decks.id("Russian"))
    for _ in range(2):
        card = col.sched.getCard()
        assert card is not None
        col.sched.answerCard(card, 4)
    assert col.db.scalar("SELECT count() FROM cards WHERE ivl > 0") == 2


def _progress(col: Any) -> tuple[list[Any], list[Any]]:
    return (
        col.db.all(f"SELECT {CARD_COLUMNS} FROM cards ORDER BY id"),
        col.db.all("SELECT * FROM revlog ORDER BY id"),
    )


def _audio(col: Any) -> dict[str, tuple[str, str]]:
    notes = [col.get_note(nid) for nid in col.find_notes("")]
    return {n["Lemma"]: (n["WordAudio"], n["SentenceAudio"]) for n in notes}


def _voices(col: Any) -> set[str]:
    """The voice in every media file the notes use (FakeTTS returns the SSML it was sent)."""
    found = set()
    for word, sentence in _audio(col).values():
        for name in re.findall(r"ankimaker-\w+\.mp3", word + sentence):
            data = (Path(col.media.dir()) / name).read_bytes().decode(errors="ignore")
            found.add(data.split('<voice name="')[1].split('"')[0])
    return found


def _ours(col: Any) -> list[Any]:
    return [m for m in col.models.all() if m["name"].startswith("ankimaker")]


def test_changing_the_voice_keeps_cards_and_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path, col: Any
) -> None:
    svetlana = _deck(monkeypatch, tmp_path, db_path, 0)
    log = _import(col, svetlana)
    assert len(log.new) == col.note_count() == col.card_count() >= 3
    assert _voices(col) == {"ru-RU-SvetlanaNeural"}
    _study(col)
    before = _progress(col)
    old_audio = _audio(col)

    dmitry = _deck(monkeypatch, tmp_path, db_path, 1, "--voice", "ru-RU-DmitryNeural")
    log = _import(col, dmitry)
    assert len(log.new) == 0 and len(log.conflicting) == 0
    assert len(log.updated) == col.note_count()
    assert _progress(col) == before  # same cards, intervals, due dates and review history
    assert _voices(col) == {"ru-RU-DmitryNeural"}
    assert _audio(col).keys() == old_audio.keys()
    assert [m["id"] for m in _ours(col)] == [MODEL_ID]


def test_adding_audio_to_a_silent_deck_keeps_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path, col: Any
) -> None:
    _import(col, _deck(monkeypatch, tmp_path, db_path, 0, "--no-audio"))
    assert set(_audio(col).values()) == {("", "")}
    _study(col)
    before = _progress(col)
    log = _import(col, _deck(monkeypatch, tmp_path, db_path, 1))
    assert len(log.new) == 0 and len(log.updated) == col.note_count()
    assert _progress(col) == before
    assert all(word and sentence for word, sentence in _audio(col).values())
    card = col.get_card(col.find_cards("")[0])
    assert card.question_av_tags() == card.answer_av_tags() == []


def test_autoplay_cards_already_studied_become_click_to_play(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path, col: Any
) -> None:
    _import(col, _deck(monkeypatch, tmp_path, db_path, 0, "--autoplay"))
    card_ids = list(col.find_cards(""))
    assert all(len(col.get_card(c).question_av_tags()) >= 2 for c in card_ids)
    _study(col)
    before = _progress(col)
    files = {p.name for p in Path(col.media.dir()).iterdir()}

    log = _import(col, _deck(monkeypatch, tmp_path, db_path, 1))
    assert len(log.new) == 0 and len(log.updated) == col.note_count()
    assert _progress(col) == before
    assert [m["id"] for m in _ours(col)] == [MODEL_ID]
    for card_id in card_ids:  # Anki has nothing left to play by itself
        card = col.get_card(card_id)
        assert card.question_av_tags() == card.answer_av_tags() == []
        assert "<audio src=" in card.question() and "<audio src=" in card.answer()
    assert {p.name for p in Path(col.media.dir()).iterdir()} == files  # same media, no copies
    check = col.media.check()
    assert list(check.unused) == [] and list(check.missing) == []
