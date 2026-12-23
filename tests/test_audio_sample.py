from __future__ import annotations

from pathlib import Path

import pytest
from fake_tts import FakeTTS

from anki_flashcard_maker.cli import main


def _args(tmp_path: Path, db_path: Path, *extra: str) -> list[str]:
    return [
        "audio-sample",
        "--db",
        str(db_path),
        "--out",
        str(tmp_path / "out"),
        "--audio-cache",
        str(tmp_path / "cache"),
        *extra,
    ]


def test_word_is_read_three_ways(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tts = FakeTTS()
    args = _args(tmp_path, db_path, "замок", "--voice", "ru-RU-DmitryNeural")
    assert main(args, tts_backend=tts) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "01-зАмок-Dmitry-ipa.mp3",
        "01-зАмок-Dmitry-mark.mp3",
        "01-зАмок-Dmitry-plain.mp3",
        "02-замОк-Dmitry-ipa.mp3",
        "02-замОк-Dmitry-mark.mp3",
        "02-замОк-Dmitry-plain.mp3",
    ]
    assert len(tts.calls) == 5  # both plain readings are the same clip
    sent = "\n".join(tts.calls)
    assert 'ph="ˈza.mək"' in sent and 'ph="zʌ.ˈmɔk"' in sent and "за́мок" in sent
    assert "0 of 2 'mark' files are identical" in capsys.readouterr().out
    assert main(args, tts_backend=(again := FakeTTS())) == 0
    assert again.calls == []


def test_marked_word_in_a_sentence_and_unknown_word(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tts = FakeTTS()
    listed = tmp_path / "list.txt"
    listed.write_text("Он не может открыть замо́к.\n\nКошка идёт.\nкошка\n", encoding="utf-8")
    args = _args(tmp_path, db_path, "--file", str(listed), "--voice", "v")
    assert main(args, tts_backend=tts) == 0
    assert len(tts.calls) == 5  # plain, mark, ipa; plain; plain
    assert 'открыть <phoneme alphabet="ipa" ph="zʌ.ˈmɔk">замок</phoneme>.' in tts.calls[2]
    assert "No usable Wiktionary IPA for: кошка" in capsys.readouterr().err


def test_dry_run_and_cap(tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tts = FakeTTS()
    assert main(_args(tmp_path, db_path, "--dry-run"), tts_backend=tts) == 0
    assert tts.calls == [] and list(tmp_path.iterdir()) == []
    assert "nothing is sent" in capsys.readouterr().out
    assert main(_args(tmp_path, db_path, "--max-tts-chars", "0"), tts_backend=tts) == 1
    assert tts.calls == []
    assert "--max-tts-chars reached" in capsys.readouterr().err


def test_yo_word_is_not_expanded(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_args(tmp_path, db_path, "ёж", "--voice", "v", "--dry-run")) == 0
    out = capsys.readouterr().out
    assert "01-ёж-v-plain.mp3" in out and "01-ёж-v-ipa.mp3" in out and "02-" not in out


def test_missing_credentials(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_args(tmp_path, db_path)) == 1
    assert "AZURE_SPEECH_KEY" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
