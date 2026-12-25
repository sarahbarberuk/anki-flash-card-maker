"""What "Check" works out before anything is paid for (D59)."""

from __future__ import annotations

import random
import shutil
import urllib.request
from pathlib import Path

import pytest
from web_world import TEXT, WebWorld, http_error, set_limits, web_world

from anki_flashcard_maker.audio import client as azure_client
from anki_flashcard_maker.audio.synth import MAX_RETRIES
from anki_flashcard_maker.planning import (
    MAX_TEXT_CHARS,
    SENTENCE_CHARS_MOST,
    PlanError,
    plan_deck,
)
from anki_flashcard_maker.usage import UsageLedger


@pytest.fixture
def web(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    with web_world(tmp_path, db_path, monkeypatch) as world:
        yield world


def _files(folder: Path) -> set[Path]:
    return {p for p in folder.rglob("*") if p.is_file()}


def test_check_sends_nothing_records_nothing_and_writes_nothing(web: WebWorld) -> None:
    before = _files(web.tmp)
    reply = web.check()
    assert [w["ru"] for w in reply["words"]] == ["находи́ть", "де́лать", "пять"]
    assert web.log == [] and web.used() == {"anthropic": 0, "azure": 0}
    assert _files(web.tmp) == before


def test_check_shows_the_time_the_most_it_uses_and_what_is_left(web: WebWorld) -> None:
    UsageLedger().reserve("azure", 100_000)
    UsageLedger().reserve("anthropic", 250_000)
    reply = web.check()
    assert reply["minutes"] >= 1
    assert reply["left"] == {"sentences": 750_000, "sound": 300_000}
    assert 0 < reply["most"]["sentences"] < 100_000 and 100 < reply["most"]["sound"] < 2000
    assert reply["percent"]["left"] == 75  # the smaller of the two
    assert 1 <= reply["percent"]["most"] <= 20


def test_a_longer_text_takes_longer(web: WebWorld) -> None:
    short, long = web.check("Он находит."), web.check(f"{TEXT} Замок. Нож из стали.")
    assert len(long["words"]) > len(short["words"]) == 1
    assert long["minutes"] >= short["minutes"]
    assert long["most"]["sound"] > short["most"]["sound"]


def test_a_deck_made_before_uses_nothing(web: WebWorld) -> None:
    assert web.make()["state"] == "done"
    reply = web.check()
    assert reply["most"] == {"sentences": 0, "sound": 0}


def test_every_meaning_a_word_could_have_is_counted(web: WebWorld) -> None:
    """Which cards they will be isn't known yet, so the most has to cover them all."""
    reply = web.check("Из стали.")
    assert reply["undecided"] >= 1
    assert reply["most"]["sound"] > 2 * SENTENCE_CHARS_MOST


def test_there_is_room_to_send_sound_again(web: WebWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    assert web.make()["state"] == "done"
    shutil.rmtree(web.audio)  # so the amount is exact: the sentences are known, the sound isn't
    refusals = iter([http_error(429)] * MAX_RETRIES)

    def busy_at_first(request: urllib.request.Request) -> bytes:
        if not request.full_url.endswith("/voices/list") and (err := next(refusals, None)):
            raise err
        return web.azure(request)

    monkeypatch.setattr(azure_client, "_open", busy_at_first)
    assert web.make()["state"] == "done"


@pytest.mark.parametrize("seed", range(6))
def test_no_deck_uses_more_than_check_said(web: WebWorld, seed: int) -> None:
    """Whatever goes wrong, over tries of the same check."""
    rng = random.Random(seed)
    text = "Он находит замок. Мы делаем пять. Нож из стали."
    checked = web.check(text)
    real = web.azure

    def answer(system: str, items: list[dict[str, str]]) -> list[dict[str, str]]:
        web.ai_status = rng.choice([200, 200, 529])
        out = []
        for it in items:
            if "options" in it:
                out.append({"id": it["id"], "lemma": it["options"][-1]["lemma"]})  # type: ignore[index]
            else:
                long = " ".join(["достопримечательность"] * 4)
                ok = rng.random() < 0.7
                ru = f"Я хочу {it['lemma']} {long}." if ok else "Да."
                out.append({"id": it["id"], "ru": ru, "en": "x"})
        return out

    web.respond = answer
    web.fail_from = 1
    for _ in range(4):
        web.clip_error = rng.choice([None, http_error(429), http_error(503), http_error(400)])
        web.api("/api/make", {"check": checked["check"], "without_missing_sound": False})
        web.finished()
    assert real is not None
    used = web.used()
    assert used["anthropic"] <= checked["most"]["sentences"]
    assert used["azure"] <= checked["most"]["sound"]


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("", "empty"),
        ("  \n ", "empty"),
        ("Hello, this is English. 123", "no_russian"),
        ("я и ты в на", "only_common"),
        ("абырвалгус", "not_in_dictionary"),
        ("Он находит. " * 400, "too_long"),
    ],
)
def test_texts_it_can_do_nothing_with(web: WebWorld, text: str, kind: str) -> None:
    assert web.workshop is not None
    with pytest.raises(PlanError) as err:
        plan_deck(
            text, web.workshop.options(Path("x.apkg")), web.workshop.ai(), web.workshop.voice()
        )
    assert err.value.kind == kind
    assert web.log == []


def test_the_longest_text_is_allowed(web: WebWorld) -> None:
    text = (TEXT + " ") * 200
    assert "check" in web.check(text[:MAX_TEXT_CHARS])
    assert "problem" in web.check(text[: MAX_TEXT_CHARS + 1])


def test_a_limit_that_leaves_no_room_is_known_at_check(web: WebWorld) -> None:
    set_limits(anthropic_usd=0.001)
    problem = web.check()["problem"]
    assert "limit" in problem["title"].lower() and "You can make more" in problem["text"]
    set_limits(azure_characters=20)
    reply = web.check()
    assert reply["sound_wont_fit"] is True
    set_limits(azure_characters=300)  # the words fit, the most doesn't
    reply = web.check()
    assert reply["sound_wont_fit"] is False and reply["might_not_fit"] is True
    set_limits()
    reply = web.check()
    assert reply["sound_wont_fit"] is reply["might_not_fit"] is False
    assert web.log == []
