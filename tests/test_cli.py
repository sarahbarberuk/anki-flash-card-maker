from __future__ import annotations

import io
from pathlib import Path

import pytest
from fake_ai import FakeBackend, Item, echo_lemma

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
    assert (
        main(["deck", str(text), "-o", str(out), "--db", str(db_path), "--no-ai", "--no-audio"])
        == 0
    )
    captured = capsys.readouterr()
    assert out.is_file()
    assert (
        f"Wrote 4 notes to {out} (2 tagged ambiguous, 0 tagged ai-resolved-ambiguity, "
        "0 with an example sentence)" in captured.out
    )
    assert "AI:" not in captured.out
    assert "Skipped 1 words with no Wiktionary entry: кошка" in captured.err


def test_deck_nothing_to_write(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Кошка.", encoding="utf-8")
    out = tmp_path / "out.apkg"
    assert main(["deck", str(text), "-o", str(out), "--db", str(db_path), "--no-ai"]) == 1
    assert not out.exists()
    assert "no notes" in capsys.readouterr().err


def test_deck_missing_db(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = tmp_path / "t.txt"
    text.write_text("Пять.", encoding="utf-8")
    assert main(["deck", str(text), "--db", str(tmp_path / "none.sqlite")]) == 1
    assert "build-db" in capsys.readouterr().err


def _deck_args(tmp_path: Path, db_path: Path, text: str, *extra: str) -> list[str]:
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
        "--no-audio",
        *extra,
    ]


def test_deck_with_ai(tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    backend = FakeBackend(echo_lemma)
    args = _deck_args(tmp_path, db_path, "Мы стали делать замок. Кошка идёт.")
    assert main(args, ai_backend=backend) == 0
    out = capsys.readouterr().out
    assert len(backend.calls) == 2  # one resolution call, one example call
    assert "tagged ai-resolved-ambiguity" in out and "4 with an example sentence" not in out
    assert "AI: 2 call(s) of 10 allowed, 0 cache hit(s)" in out
    again = FakeBackend(echo_lemma)
    assert main(args, ai_backend=again) == 0
    assert again.calls == []
    assert "AI: 0 call(s)" in capsys.readouterr().out


def test_deck_dry_run_writes_and_sends_nothing(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend = FakeBackend(echo_lemma)
    args = _deck_args(tmp_path, db_path, "Мы стали делать замок.", "--dry-run")
    assert main(args, ai_backend=backend) == 0
    assert backend.calls == []
    assert not (tmp_path / "out.apkg").exists()
    assert not (tmp_path / "ai.sqlite").exists()
    out = capsys.readouterr().out
    assert "Dry run" in out and '"sentence": "Мы стали делать замок."' in out


def test_deck_cap_zero_falls_back(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backend = FakeBackend(echo_lemma)
    args = _deck_args(tmp_path, db_path, "Мы стали делать.", "--max-api-calls", "0")
    assert main(args, ai_backend=backend) == 0
    assert backend.calls == []
    captured = capsys.readouterr()
    assert (
        "1 tagged ambiguous, 0 tagged ai-resolved-ambiguity, 0 with an example sentence"
        in captured.out
    )
    assert "--max-api-calls reached" in captured.err


def test_deck_reports_rejected_examples(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def too_short(system: str, items: list[Item]) -> list[Item]:
        return [{"id": it["id"], "ru": "Да.", "en": "Yes."} for it in items]

    args = _deck_args(tmp_path, db_path, "Мы делаем.")
    assert main(args, ai_backend=FakeBackend(too_short)) == 0
    assert "No example for 1 word(s): делать (1 words, not 5–12)" in capsys.readouterr().err


def test_deck_without_credentials_suggests_no_ai(
    tmp_path: Path, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # No fake backend: the real one finds no credentials (conftest blocks the client).
    assert main(_deck_args(tmp_path, db_path, "Мы делаем.")) == 1
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" in err and "--no-ai" in err
    assert not (tmp_path / "out.apkg").exists()
