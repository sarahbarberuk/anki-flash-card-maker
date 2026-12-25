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
from fake_ai import FakeBackend, Item, echo_lemma
from fake_tts import FakeTTS
from fake_world import World

from anki_flashcard_maker.ai.client import AITransientError
from anki_flashcard_maker.apkg import MODEL_ID
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.notes import NoteData, render_fields, spoken_forms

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


def _as_before_d60(note: NoteData, *, autoplay: bool = False) -> dict[str, str]:
    """Every word's button after the headword, imperfective first."""
    fields = render_fields(note, autoplay=autoplay)
    button = r'<span class="audio">(<audio [^>]*></audio>)</span>'
    names = [note.word_audio[form] for form in spoken_forms(note.entries)]
    audio = "".join(f'<audio src="{n}" controls preload="none"></audio>' for n in names)
    return fields | {"AspectPair": re.sub(button, "", fields["AspectPair"]), "WordAudio": audio}


def test_moving_the_buttons_keeps_progress_and_clips(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db_path: Path, col: Any
) -> None:
    with monkeypatch.context() as before_d60:
        before_d60.setattr("anki_flashcard_maker.apkg.render_fields", _as_before_d60)
        _import(col, _deck(monkeypatch, tmp_path, db_path, 0))
    verb = _fields(col)["находи́ть"]
    assert verb["WordAudio"].count("<audio") == 2 and "<audio" not in verb["AspectPair"]
    _study(col)
    progress = _progress(col)
    clips = {p.name for p in (tmp_path / "audio").iterdir()}
    media = {p.name for p in Path(col.media.dir()).iterdir()}

    log = _import(col, _deck(monkeypatch, tmp_path, db_path, 1))
    assert len(log.new) == 0 and len(log.updated) == col.note_count()
    assert _progress(col) == progress
    assert [m["id"] for m in _ours(col)] == [MODEL_ID]
    verb = _fields(col)["находи́ть"]
    assert verb["WordAudio"].count("<audio") == verb["AspectPair"].count("<audio") == 1
    assert {p.name for p in (tmp_path / "audio").iterdir()} == clips  # nothing made again
    assert {p.name for p in Path(col.media.dir()).iterdir()} == media
    check = col.media.check()
    assert list(check.unused) == [] and list(check.missing) == []


# Problems with the AI never remove what is already in Anki (D58)


def _fields(col: Any) -> dict[str, dict[str, str]]:
    return {n["Lemma"]: dict(n.items()) for n in map(col.get_note, col.find_notes(""))}


@pytest.fixture
def studied(world: World, monkeypatch: pytest.MonkeyPatch, col: Any) -> World:
    """A complete deck, imported and partly learned. The next one is made later, by an AI that has
    to write every sentence again."""
    monkeypatch.setattr("genanki.package.time", SimpleNamespace(time=lambda: START))
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    assert world.deck(text=TEXT) == 0
    _import(col, world.out)
    assert all(n["Example"] and n["SentenceAudio"] for n in _fields(col).values())
    _study(col)
    world.ai_cache.unlink()
    monkeypatch.setattr("genanki.package.time", SimpleNamespace(time=lambda: START + 600))
    return world


@pytest.mark.parametrize("problem", ["down", "cap"])
def test_an_ai_failure_leaves_the_complete_deck_to_import(
    studied: World, col: Any, problem: str
) -> None:
    fields, progress, deck = _fields(col), _progress(col), studied.out.read_bytes()

    def down(system: str, items: list[Item]) -> list[Item]:
        raise AITransientError("API error 529")

    if problem == "down":
        studied.respond = down
    assert studied.deck(*(["--max-api-calls", "1"] if problem == "cap" else []), text=TEXT) == 1
    assert studied.out.read_bytes() == deck
    _import(col, studied.out)
    assert _fields(col) == fields and _progress(col) == progress


def test_a_word_left_out_is_not_changed_by_the_import(studied: World, col: Any) -> None:
    fields, progress = _fields(col), _progress(col)

    def new_sentences_but_one(system: str, items: list[Item]) -> list[Item]:
        out = echo_lemma(system, items)
        for item, answer in zip(items, out, strict=True):
            if "ru" in answer:
                bad = item["lemma"] == "делать"
                answer["ru"] = "Да." if bad else answer["ru"].replace("сегодня", "завтра")
        return out

    studied.respond = new_sentences_but_one
    assert studied.deck(text=TEXT) == 0
    log = _import(col, studied.out)
    after = _fields(col)
    assert len(log.updated) == len(fields) - 1 and len(log.new) == 0
    assert after["де́лать"] == fields["де́лать"]
    others = [n for lemma, n in after.items() if lemma != "де́лать"]
    assert others and all("завтра" in n["Example"] and n["SentenceAudio"] for n in others)
    assert _progress(col) == progress


def test_no_ai_removes_sentences_as_it_warns(
    studied: World, col: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    lemmas = _fields(col).keys()
    assert studied.deck("--no-ai", text=TEXT) == 0
    assert "removes existing sentences and their sound" in capsys.readouterr().err
    _import(col, studied.out)
    after = _fields(col)
    assert all(not after[k]["Example"] and not after[k]["SentenceAudio"] for k in lemmas)
    assert all(after[k]["WordAudio"] for k in lemmas)
