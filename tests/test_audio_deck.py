"""Audio in decks: which clips are made, what lands in the .apkg, flags and the dry run."""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fake_ai import FakeBackend, echo_lemma
from fake_tts import FakeTTS

from anki_flashcard_maker.apkg import AUDIO_SCRIPT, MODEL, MODEL_ID, MODEL_NAME, note_guid
from anki_flashcard_maker.audio.client import DEFAULT_VOICE, TTSRefused, choose_voice
from anki_flashcard_maker.audio.deck import plan_audio
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.notes import FIELDS, CardExample, build_notes, spoken_forms
from anki_flashcard_maker.pipeline import extract_lemmas
from anki_flashcard_maker.resolution import resolve_occurrences
from anki_flashcard_maker.wiktionary.lookup import WiktionaryDB


def _sources(html: str) -> list[str]:
    return re.findall(r'<audio src="([^"]+)" controls preload="none"></audio>', html)


def _args(tmp_path: Path, db_path: Path, text: str, *extra: str) -> list[str]:
    path = tmp_path / "t.txt"
    path.write_text(text, encoding="utf-8")
    return [
        "deck",
        str(path),
        "-o",
        str(tmp_path / "out.apkg"),
        "--db",
        str(db_path),
        "--ai-cache",
        str(tmp_path / "ai.sqlite"),
        "--audio-cache",
        str(tmp_path / "audio"),
        *extra,
    ]


def _read(apkg: Path, tmp_path: Path) -> tuple[dict[str, dict[str, str]], dict[str, bytes]]:
    """Fields by note GUID, and the media files by name."""
    with zipfile.ZipFile(apkg) as z:
        z.extract("collection.anki2", tmp_path)
        names: dict[str, str] = json.loads(z.read("media"))
        media = {name: z.read(index) for index, name in names.items()}
    con = sqlite3.connect(tmp_path / "collection.anki2")
    try:
        rows = con.execute("SELECT guid, flds FROM notes").fetchall()
    finally:
        con.close()
    notes = {g: dict(zip(FIELDS, f.split("\x1f"), strict=True)) for g, f in rows}
    return notes, media


@pytest.mark.parametrize(
    ("lemma", "expected"),
    [
        ("находить", ["находи́ть", "найти́"]),
        ("найти", ["находи́ть", "найти́"]),  # imperfective first, whichever the card is for
        ("использовать", ["испо́льзовать"]),  # biaspectual: one form
        ("замок", ["за́мок", "замо́к"]),
        ("сталь", ["сталь"]),
    ],
)
def test_spoken_forms(db_path: Path, lemma: str, expected: list[str]) -> None:
    with WiktionaryDB(db_path) as db:
        assert spoken_forms(tuple(db.lookup(lemma))) == expected


def test_words_use_ipa_and_sentences_are_plain(db_path: Path) -> None:
    with WiktionaryDB(db_path) as db:
        notes, _ = build_notes(resolve_occurrences(extract_lemmas("Он находит.")), db)
    notes[0].example = CardExample("Он хочет находить старый замок.", "x")
    (clips,) = plan_audio(notes, FakeTTS(), "ru-RU-X").notes
    assert [c.body for c in clips.words] == [
        '<phoneme alphabet="ipa" ph="nə.xʌ.ˈdʲitʲ">находить</phoneme>',
        '<phoneme alphabet="ipa" ph="nʌj.ˈtʲi">найти</phoneme>',
    ]
    assert clips.sentence is not None
    assert clips.sentence.body == "Он хочет находить старый замок."


def test_word_without_ipa_is_plain_and_listed(db_path: Path) -> None:
    with WiktionaryDB(db_path) as db:
        notes, _ = build_notes(resolve_occurrences(extract_lemmas("Он находит.")), db)
    notes[0].pronunciations = {}
    plan = plan_audio(notes, FakeTTS(), "ru-RU-X")
    assert [c.body for c in plan.clips] == ["находить", "найти"]
    assert plan.unverified_stress == ["находи́ть", "найти́"]


def test_deck_with_audio(tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = _args(tmp_path, db_path, "Он находит.")
    tts = FakeTTS()
    assert main(args, ai_backend=FakeBackend(echo_lemma), tts_backend=tts) == 0
    assert len(tts.calls) == 3
    notes, media = _read(tmp_path / "out.apkg", tmp_path)
    fields = notes[note_guid("находить")]
    words = [*_sources(fields["WordAudio"]), *_sources(fields["AspectPair"])]
    assert len(words) == 2 and len(_sources(fields["WordAudio"])) == 1  # one beside each word
    said = [media[name].decode(errors="ignore") for name in words]  # MP3 bytes around the SSML
    assert "находить" in said[0] and "найти" in said[1]
    (sentence,) = _sources(fields["SentenceAudio"])
    assert set(media) == {*words, sentence}
    assert "[sound:" not in "".join(fields.values())
    assert DEFAULT_VOICE in capsys.readouterr().out
    # The same text again sends nothing.
    again = FakeTTS()
    assert main(args, ai_backend=FakeBackend(echo_lemma), tts_backend=again) == 0
    assert again.calls == []
    assert "0 character(s) sent" in capsys.readouterr().out


def test_autoplay_option_reuses_the_same_clips(tmp_path: Path, db_path: Path) -> None:
    args = _args(tmp_path, db_path, "Он находит.")
    assert main(args, ai_backend=FakeBackend(echo_lemma), tts_backend=FakeTTS()) == 0
    clicked, clicked_media = _read(tmp_path / "out.apkg", tmp_path)
    tts = FakeTTS()
    assert main([*args, "--autoplay"], ai_backend=FakeBackend(echo_lemma), tts_backend=tts) == 0
    assert tts.calls == []
    auto, auto_media = _read(tmp_path / "out.apkg", tmp_path)
    assert auto_media == clicked_media
    guid = note_guid("находить")
    names = _sources(clicked[guid]["WordAudio"])
    assert auto[guid]["WordAudio"] == "".join(f"[sound:{n}]" for n in names)
    assert "<audio" not in auto[guid]["SentenceAudio"]


def test_script_is_not_read_as_a_template_field() -> None:
    assert not {"{{", "}}"} & {AUDIO_SCRIPT[i : i + 2] for i in range(len(AUDIO_SCRIPT))}
    assert "autoplay" not in AUDIO_SCRIPT


def test_another_voice_changes_only_the_audio(tmp_path: Path, db_path: Path) -> None:
    decks = []
    for voice in ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"):
        args = _args(tmp_path, db_path, "Он находит замок.", "--voice", voice)
        assert main(args, ai_backend=FakeBackend(echo_lemma), tts_backend=FakeTTS()) == 0
        decks.append(_read(tmp_path / "out.apkg", tmp_path))
    (old, old_media), (new, new_media) = decks
    assert old.keys() == new.keys()  # same GUIDs, so Anki updates instead of adding
    assert not old_media.keys() & new_media.keys()
    for guid in old:
        changed = {name for name in FIELDS if old[guid][name] != new[guid][name]}
        verb = {"AspectPair"} if old[guid]["AspectPair"] else set()  # the other form's button
        assert changed == {"WordAudio", "SentenceAudio"} | verb


def test_voice_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    assert choose_voice(None) == DEFAULT_VOICE == "ru-RU-SvetlanaNeural"
    monkeypatch.setenv("AZURE_SPEECH_VOICE", "ru-RU-DmitryNeural")
    assert choose_voice(None) == "ru-RU-DmitryNeural"
    assert choose_voice("ru-RU-DariyaNeural") == "ru-RU-DariyaNeural"
    with pytest.raises(ValueError, match="not a Russian"):
        choose_voice("en-US-AvaNeural")


def test_cap_and_refusal_write_a_deck_only_if_allowed(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args(tmp_path, db_path, "Он находит.", "--no-ai")
    assert main([*args, "--max-tts-chars", "60"], tts_backend=FakeTTS()) == 1
    err = capsys.readouterr().err
    assert "--max-tts-chars reached: 1 clip(s)" in err
    assert "Audio missing on 1 note(s): находить" in err and "removes existing sound" in err
    refused = FakeTTS(errors=[TTSRefused("quota")])
    assert main(args, tts_backend=refused) == 1
    assert "quota" in capsys.readouterr().err
    assert not (tmp_path / "out.apkg").exists()
    refused = FakeTTS(errors=[TTSRefused("quota")])
    assert main([*args, "--allow-missing-sound"], tts_backend=refused) == 0
    assert "Audio stopped early: quota" in capsys.readouterr().err


def test_no_audio_and_missing_key(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args(tmp_path, db_path, "Он находит.", "--no-ai")
    assert main(args) == 1  # the real backend, without credentials
    err = capsys.readouterr().err
    assert "AZURE_SPEECH_KEY" in err and "--no-audio" in err
    assert not (tmp_path / "out.apkg").exists()
    assert main([*args, "--no-audio"]) == 0
    assert "removes existing sound" in capsys.readouterr().err
    notes, media = _read(tmp_path / "out.apkg", tmp_path)
    assert media == {} and notes[note_guid("находить")]["WordAudio"] == ""


def test_dry_run(tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tts = FakeTTS()
    backend = FakeBackend(echo_lemma)
    args = _args(tmp_path, db_path, "Он находит.", "--dry-run")
    assert main(args, ai_backend=backend, tts_backend=tts) == 0
    out = capsys.readouterr().out
    assert "about 3 request(s)" in out and "1 example sentence(s) are not written yet" in out
    assert main([*args, "--no-ai"], tts_backend=tts) == 0
    assert "To send: 2 request(s)" in capsys.readouterr().out
    assert tts.calls == [] and backend.calls == []
    assert [p.name for p in tmp_path.iterdir()] == ["t.txt"]


def test_note_type_schema_is_pinned() -> None:
    """Changing any of these makes Anki refuse to update existing notes (D40)."""
    assert (MODEL_ID, MODEL_NAME) == (1_734_598_203, "ankimaker Russian (v3)")
    assert [t["name"] for t in MODEL.templates] == ["Russian → English"]
    assert FIELDS == (
        "Lemma",
        "PosBadge",
        "AspectPair",
        "PresentForms",
        "Example",
        "ExampleTranslation",
        "Answer",
        "Etymology",
        "ExampleSource",
        "WordAudio",
        "SentenceAudio",
    )
