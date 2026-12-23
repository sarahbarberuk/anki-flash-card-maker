from __future__ import annotations

import io
from pathlib import Path

import pytest

from anki_flashcard_maker.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"


def test_lemmas_from_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("Мы стали делать замок"))
    assert main(["lemmas"]) == 0
    out = capsys.readouterr().out
    assert "AMBIGUOUS" in out
    assert "стать" in out
    assert "сталь" in out
    assert "делать" in out
    assert "замок" in out
    assert "    Мы стали" not in out  # sentence hidden by default
    heads = [line for line in out.splitlines() if not line.startswith(" ")]
    assert not any(h.startswith("мы") for h in heads)  # stopword dropped


def test_lemmas_from_file_keep_stopwords(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Мы идём.", encoding="utf-8")
    assert main(["lemmas", str(text), "--keep-stopwords"]) == 0
    assert "мы" in capsys.readouterr().out


def test_build_db_reports_count(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "x.sqlite"
    assert main(["build-db", str(FIXTURE), "--out", str(out)]) == 0
    assert out.is_file()
    assert "entries" in capsys.readouterr().out


def test_build_db_missing_dump(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["build-db", str(tmp_path / "nope.jsonl"), "--out", str(tmp_path / "o")]) == 1
    assert "not found" in capsys.readouterr().err


def test_lookup_homographs(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "замок", "--db", str(db_path)]) == 0
    out = capsys.readouterr().out
    assert "за́мок" in out
    assert "замо́к" in out


def test_lookup_partner(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "делать", "--db", str(db_path)]) == 0
    assert "сде́лать" in capsys.readouterr().out


def test_lookup_unknown_word(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "ъъъ", "--db", str(db_path)]) == 1
    assert "No Wiktionary entry" in capsys.readouterr().err


def test_lookup_missing_db(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lookup", "замок", "--db", str(tmp_path / "none.sqlite")]) == 1
    assert "build-db" in capsys.readouterr().err


def test_lemmas_context_shows_sentence(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("Мы стали делать замок"))
    assert main(["lemmas", "--context"]) == 0
    assert "    Мы стали делать замок" in capsys.readouterr().out


def test_lemmas_drops_names_unless_kept(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("Дональд Трамп в США"))
    assert main(["lemmas"]) == 0
    out = capsys.readouterr().out
    assert "сша" in out
    assert "дональд" not in out
    assert "трамп" not in out
    monkeypatch.setattr("sys.stdin", io.StringIO("Дональд Трамп в США"))
    assert main(["lemmas", "--keep-names"]) == 0
    out = capsys.readouterr().out
    assert "дональд" in out
    assert "трамп" in out


def test_deck(tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Мы стали делать замок. Кошка идёт.", encoding="utf-8")
    out = tmp_path / "out.apkg"
    assert main(["deck", str(text), "-o", str(out), "--db", str(db_path)]) == 0
    captured = capsys.readouterr()
    assert out.is_file()
    assert (
        f"Wrote 4 notes to {out} (2 tagged ambiguous, 1 with an example sentence)" in captured.out
    )
    assert "Skipped 1 words with no Wiktionary entry: кошка" in captured.err


def test_deck_nothing_to_write(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Кошка.", encoding="utf-8")
    out = tmp_path / "out.apkg"
    assert main(["deck", str(text), "-o", str(out), "--db", str(db_path)]) == 1
    assert not out.exists()
    assert "no notes" in capsys.readouterr().err


def test_deck_missing_db(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Пять.", encoding="utf-8")
    assert main(["deck", str(text), "--db", str(tmp_path / "none.sqlite")]) == 1
    assert "build-db" in capsys.readouterr().err
