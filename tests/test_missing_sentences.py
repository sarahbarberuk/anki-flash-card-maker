"""No card loses its sentence because the AI failed (D58). An import replaces every field, so a card
without a sentence would remove the one already in Anki, and its sound."""

from __future__ import annotations

import time

import pytest
from fake_ai import Item, Responder, echo_lemma
from fake_world import OLD_DECK, World

from anki_flashcard_maker.ai.client import (
    AIBatchFailed,
    AICredentialsError,
    AITransientError,
)
from anki_flashcard_maker.usage import MonthlyLimitReached

TEXT = "Он находит. Мы делаем пять."  # three words, none of them ambiguous
AMBIGUOUS = "Нож из стали. Мы делаем."


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda seconds: None)


def _raises(error: Exception, *, only: str = "") -> Responder:
    """The AI fails; with `only`, just for the readings or just for the sentences."""

    def respond(system: str, items: list[Item]) -> list[Item]:
        kind = "readings" if "options" in items[0] else "sentences"
        if only in ("", kind):
            raise error
        return echo_lemma(system, items)

    return respond


def _bad_for(*lemmas: str) -> Responder:
    """No valid sentence for these words."""

    def respond(system: str, items: list[Item]) -> list[Item]:
        out = echo_lemma(system, items)
        for item, answer in zip(items, out, strict=True):
            if item.get("lemma") in lemmas:
                answer["ru"] = "Да."
        return out

    return respond


# The AI fails, or something stops it


FAILURES = {
    "busy": AITransientError("API error 529"),
    "refused": AIBatchFailed("stop reason refusal"),
    "no key": AICredentialsError("no key"),
    "monthly limit": MonthlyLimitReached("this month's limit"),
}


@pytest.mark.parametrize("only", ["readings", "sentences"])
@pytest.mark.parametrize("error", FAILURES.values(), ids=FAILURES.keys())
def test_no_deck_if_the_ai_fails(
    world: World, capsys: pytest.CaptureFixture[str], error: Exception, only: str
) -> None:
    world.respond = _raises(error, only=only)
    assert world.deck(text=AMBIGUOUS) == 1
    assert world.out.read_bytes() == OLD_DECK
    assert "clip" not in world.log  # no sound is paid for either
    captured = capsys.readouterr()
    assert "Wrote" not in captured.out and "Traceback" not in captured.err
    assert str(error) in captured.err.split("error:")[1]
    world.respond = echo_lemma
    assert world.deck(text=AMBIGUOUS) == 0


def test_the_error_says_what_to_do_and_what_no_ai_would_remove(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.respond = _raises(AITransientError("API error 529"))
    assert world.deck(text=TEXT) == 1
    err = capsys.readouterr().err
    assert "No deck was written" in err and "run it again" in err
    assert "--no-ai" in err and "removes existing sentences and their sound" in err


@pytest.mark.parametrize("cap", ["0", "1"])
def test_no_deck_if_the_call_cap_stops_it(
    world: World, capsys: pytest.CaptureFixture[str], cap: str
) -> None:
    """At 0 no reading is chosen; at 1 the readings are, but no sentence is written."""
    assert world.deck("--max-api-calls", cap, text=AMBIGUOUS) == 1
    assert world.out.read_bytes() == OLD_DECK
    assert "clip" not in world.log
    err = capsys.readouterr().err
    assert f"--max-api-calls {cap}" in err and "No deck was written" in err
    # What was paid for is kept: running it again continues.
    if cap == "1":
        assert world.deck("--max-api-calls", "1", text=AMBIGUOUS) == 0


def test_a_retry_the_cap_stops_also_writes_no_deck(world: World) -> None:
    world.respond = _bad_for("делать")
    assert world.deck("--max-api-calls", "1", text=TEXT) == 1
    assert world.out.read_bytes() == OLD_DECK


def test_finished_sentences_are_kept_when_a_later_call_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One word a call: the first is written, then the AI goes down."""
    monkeypatch.setattr("anki_flashcard_maker.ai.batch.BATCH_SIZE", 1)
    asked: list[str] = []

    def one_then_down(system: str, items: list[Item]) -> list[Item]:
        asked.extend(it["lemma"] for it in items)
        if len(asked) > 1:
            raise AIBatchFailed("API error 400")
        return echo_lemma(system, items)

    world.respond = one_then_down
    assert world.deck(text=TEXT) == 1
    assert world.out.read_bytes() == OLD_DECK
    first = asked[0]

    def again(system: str, items: list[Item]) -> list[Item]:
        assert first not in [it["lemma"] for it in items]
        return echo_lemma(system, items)

    world.respond = again
    assert world.deck(text=TEXT) == 0
    assert all(n["Example"] and n["SentenceAudio"] for n in world.notes().values())


# The AI answers, but gives no valid sentence for a word


def test_a_word_with_no_valid_sentence_is_left_out_and_listed_last(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.respond = _bad_for("делать")
    assert world.deck(text=TEXT) == 0
    notes = world.notes()
    assert set(notes) == {"находить", "пять"}
    assert all(n["Example"] and n["WordAudio"] and n["SentenceAudio"] for n in notes.values())
    captured = capsys.readouterr()
    last = captured.err.strip().splitlines()[-1]
    assert "Left out" in last and "делать (1 words, not 5–12)" in last
    assert "aren't changed" in last
    assert "находить" not in last and "Wrote 2 notes" in captured.out
    # No sound was made for it: three words said, and two sentences.
    assert world.log.count("clip") == world.files_in_deck() == 5
    # Asked again next time.
    world.respond = echo_lemma
    assert world.deck(text=TEXT) == 0
    assert "делать" in world.notes()
    assert "Left out" not in capsys.readouterr().err


def test_a_word_missing_from_the_reply_is_left_out(world: World) -> None:
    world.respond = lambda system, items: [
        a for a, it in zip(echo_lemma(system, items), items, strict=True) if it["lemma"] != "делать"
    ]
    assert world.deck("--no-audio", text=TEXT) == 0
    assert set(world.notes()) == {"находить", "пять"}


def test_no_deck_if_no_words_are_left(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.respond = _bad_for("находить", "делать", "пять")
    assert world.deck(text=TEXT) == 1
    assert world.out.read_bytes() == OLD_DECK
    assert "clip" not in world.log
    err = capsys.readouterr().err
    assert "error:" in err and "No deck was written" in err
    assert all(word in err for word in ("находить", "делать", "пять"))


def test_an_invalid_reading_still_takes_the_likeliest_one(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """The AI answered, so this is about one word, and its card is complete (D32)."""

    def wrong(system: str, items: list[Item]) -> list[Item]:
        if "options" in items[0]:
            return [{"id": it["id"], "lemma": "кошка"} for it in items]
        return echo_lemma(system, items)

    world.respond = wrong
    assert world.deck(text=AMBIGUOUS) == 0
    assert "tagged ambiguous" in capsys.readouterr().out
    assert all(n["Example"] for n in world.notes().values())


# --no-ai


@pytest.mark.parametrize("extra", [[], ["--no-audio"]])
def test_no_ai_still_works_and_warns(
    world: World, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    assert world.deck("--no-ai", *extra, text=TEXT) == 0
    assert "ai" not in world.log
    assert len(world.notes()) == 3
    assert "removes existing sentences and their sound" in capsys.readouterr().err


def test_a_deck_with_ai_gives_no_such_warning(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert world.deck(text=TEXT) == 0
    assert world.deck("--no-ai", "--dry-run", text=TEXT) == 0  # nothing is written
    assert "removes existing" not in capsys.readouterr().err


def test_the_help_says_what_no_ai_removes(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        world.deck("--help")
    text = " ".join(capsys.readouterr().out.split())
    assert "removes existing sentences and their sound" in text
