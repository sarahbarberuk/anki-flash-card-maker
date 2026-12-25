"""No deck with missing sound unless the user asks for it, and no AI spending if the voice service
isn't working (D51, D57). The real AzureBackend runs over a fake network."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from fake_ai import FakeBackend, echo_lemma
from fake_tts import silent_mp3

from anki_flashcard_maker import usage
from anki_flashcard_maker.audio import client
from anki_flashcard_maker.audio.synth import Pacer
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.usage import UsageLedger

VOICE = "ru-RU-SvetlanaNeural"
OLD_DECK = b"the deck from last time"
TEXT = "Он находит замок."
ALLOW = "--allow-missing-sound"


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "", Message(), io.BytesIO())


class World:
    """Azure and the AI, both fake, and one list of what reached them, in order."""

    def __init__(self, tmp_path: Path, db_path: Path) -> None:
        self.log: list[str] = []
        self.voices: Any = [{"ShortName": VOICE}]
        self.check_error: Exception | None = None
        # The clip with this number (from 1), and those after it, get this error or reply.
        self.fail_from = 0
        self.failure: Exception | bytes = b""
        self.only_once = False
        self.out = tmp_path / "out.apkg"
        self.out.write_bytes(OLD_DECK)
        self._tmp, self._db = tmp_path, db_path

    def open(self, request: urllib.request.Request) -> bytes:
        if request.full_url.endswith("/voices/list"):
            self.log.append("check")
            if self.check_error:
                raise self.check_error
            return (
                self.voices if isinstance(self.voices, bytes) else json.dumps(self.voices).encode()
            )
        self.log.append("clip")
        assert isinstance(request.data, bytes)
        n = self.log.count("clip")
        if self.fail_from and (n == self.fail_from if self.only_once else n >= self.fail_from):
            if isinstance(self.failure, Exception):
                raise self.failure
            return self.failure
        return silent_mp3(request.data.decode())

    def _answer(self, system: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.log.append("ai")
        return echo_lemma(system, items)

    def deck(self, *extra: str, text: str = TEXT) -> int:
        (self._tmp / "t.txt").write_text(text, encoding="utf-8")
        args = ["deck", str(self._tmp / "t.txt"), "-o", str(self.out), "--db", str(self._db)]
        args += ["--ai-cache", str(self._tmp / "ai.sqlite")]
        args += ["--audio-cache", str(self._tmp / "audio"), *extra]
        return main(args, ai_backend=FakeBackend(self._answer))

    def files_in_deck(self) -> int:
        with zipfile.ZipFile(self.out) as z:
            return len(json.loads(z.read("media")))


@pytest.fixture
def world(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp_path, db_path)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    monkeypatch.setattr(client, "_open", world.open)
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)
    return world


def _limit_azure(characters: int) -> None:
    usage.SETTINGS_PATH.write_text(
        f"[monthly_limits]\nazure_characters = {characters}\n", encoding="utf-8"
    )


# Some sound can't be made. TEXT needs four words said.


def _fail(failure: Exception | bytes, *, once: bool = False) -> Callable[[World], list[str]]:
    def set_up(world: World) -> list[str]:
        world.fail_from, world.failure, world.only_once = 3, failure, once
        return []

    return set_up


def _cap(world: World) -> list[str]:
    return ["--max-tts-chars", "120"]


def _month(world: World) -> list[str]:
    _limit_azure(120)
    return []


PROBLEMS = {
    "one clip refused": _fail(_http_error(400), once=True),
    "key expires": _fail(_http_error(401)),
    "quota": _fail(_http_error(403)),
    "rate limit": _fail(_http_error(429)),
    "service down": _fail(_http_error(503)),
    "network": _fail(urllib.error.URLError("down")),
    "not audio": _fail(b"<html>", once=True),
    "run cap": _cap,
    "monthly limit": _month,
}


@pytest.mark.parametrize("problem", PROBLEMS.values(), ids=PROBLEMS.keys())
def test_missing_sound_writes_no_deck_unless_asked(
    world: World, capsys: pytest.CaptureFixture[str], problem: Callable[[World], list[str]]
) -> None:
    extra = ["--no-ai", *problem(world)]
    assert world.deck(*extra) == 1
    assert world.out.read_bytes() == OLD_DECK
    captured = capsys.readouterr()
    assert "Wrote" not in captured.out
    assert "error:" in captured.err and "No deck was written" in captured.err
    # The choice is offered with what it would do.
    assert ALLOW in captured.err and "removes existing sound" in captured.err

    # Asked for: the same problem again, with the finished clips kept.
    if world.fail_from:
        world.fail_from = world.log.count("clip") + 1
    assert (
        world.deck(*extra, ALLOW, *(["--max-tts-chars", "0"] if "--max-tts-chars" in extra else []))
        == 0
    )
    assert 2 <= world.files_in_deck() < 4
    err = capsys.readouterr().err
    assert "Audio missing on" in err and "removes existing sound" in err

    # And once the problem is gone, a complete deck needs no permission and gives no warning.
    world.fail_from = 0
    _limit_azure(400_000)
    assert world.deck("--no-ai") == 0
    assert world.files_in_deck() == 4
    assert "removes existing sound" not in capsys.readouterr().err


def test_no_sound_at_all_can_be_chosen(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.fail_from, world.failure = 1, _http_error(403)
    assert world.deck("--no-ai") == 1
    assert world.deck("--no-ai", ALLOW) == 0
    assert world.files_in_deck() == 0
    assert "removes existing sound" in capsys.readouterr().err


def test_a_mistyped_voice_is_an_error_even_if_missing_sound_is_allowed(world: World) -> None:
    """It would silence every card, which isn't what the choice is for."""
    world.voices = [{"ShortName": "ru-RU-DmitryNeural"}]
    world.fail_from, world.failure = 1, _http_error(400)
    assert world.deck("--no-ai", ALLOW) == 1
    assert world.deck(ALLOW) == 1
    assert world.out.read_bytes() == OLD_DECK
    assert "ai" not in world.log


# The voice service is checked before the AI is paid


def test_the_service_is_checked_once_before_the_ai(world: World) -> None:
    assert world.deck() == 0
    assert world.log[:2] == ["check", "ai"]
    assert world.log.count("check") == 1
    assert world.log.count("clip") == world.files_in_deck()


def _no_key(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AZURE_SPEECH_KEY")


def _check_fails(error: Exception) -> Callable[[World, pytest.MonkeyPatch], None]:
    def set_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        world.check_error = error

    return set_up


def _voices(reply: Any) -> Callable[[World, pytest.MonkeyPatch], None]:
    def set_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        world.voices = reply

    return set_up


def _month_used_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit_azure(50)
    UsageLedger().reserve("azure", 50)


BROKEN = {
    "no key": _no_key,
    "401": _check_fails(_http_error(401)),
    "403": _check_fails(_http_error(403)),
    "429": _check_fails(_http_error(429)),
    "503": _check_fails(_http_error(503)),
    "network": _check_fails(urllib.error.URLError("down")),
    "a login page": _voices(b"<html>"),
    "an odd reply": _voices({"error": "x"}),
    "no voices": _voices([]),
    "the month's limit is used up": _month_used_up,
}


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN.keys())
def test_nothing_is_spent_on_ai_if_sound_is_not_working(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    broken: Callable[[World, pytest.MonkeyPatch], None],
) -> None:
    broken(world, monkeypatch)
    assert world.deck() == 1
    assert "ai" not in world.log and "clip" not in world.log
    assert world.out.read_bytes() == OLD_DECK
    err = capsys.readouterr().err
    assert "No deck was written" in err and "Traceback" not in err


def test_ai_goes_on_without_sound_if_that_was_chosen(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert world.deck("--no-ai", text="Он находит.") == 0  # these two words are cached
    world.log.clear()
    world.check_error = _http_error(403)
    assert world.deck(ALLOW, text="Он находит.") == 0
    assert "ai" in world.log and "clip" not in world.log  # known to be off, so it isn't asked
    assert world.files_in_deck() == 2  # but not the new sentence
    assert "removes existing sound" in capsys.readouterr().err


def test_a_finished_deck_is_rebuilt_without_sending_anything(world: World) -> None:
    assert world.deck() == 0
    clips = world.files_in_deck()
    world.log.clear()
    assert world.deck() == 0
    assert world.log == []  # not even the check
    assert world.files_in_deck() == clips


def test_no_check_without_sound_or_in_a_dry_run(world: World) -> None:
    assert world.deck("--dry-run") == 0
    assert world.log == []
    assert world.deck("--no-audio") == 0
    assert set(world.log) == {"ai"}


def test_the_help_says_what_the_choice_does(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["deck", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert ALLOW in text and "removes existing sound" in text
