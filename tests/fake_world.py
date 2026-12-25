"""`deck` run from start to end over a fake Azure network and a fake AI."""

from __future__ import annotations

import io
import json
import sqlite3
import urllib.error
import urllib.request
import zipfile
from email.message import Message
from pathlib import Path
from typing import Any

from fake_ai import FakeBackend, Responder, echo_lemma
from fake_tts import silent_mp3

from anki_flashcard_maker import usage
from anki_flashcard_maker.cli import main
from anki_flashcard_maker.normalize import strip_stress
from anki_flashcard_maker.notes import FIELDS

VOICE = "ru-RU-SvetlanaNeural"
OLD_DECK = b"the deck from last time"
TEXT = "Он находит замок."


def http_error(code: int) -> urllib.error.HTTPError:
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
        self.respond: Responder = echo_lemma
        self.out = tmp_path / "out.apkg"
        self.out.write_bytes(OLD_DECK)
        self.audio, self.ai_cache = tmp_path / "audio", tmp_path / "ai.sqlite"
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
        return self.respond(system, items)

    def deck(self, *extra: str, text: str = TEXT) -> int:
        (self._tmp / "t.txt").write_text(text, encoding="utf-8")
        args = ["deck", str(self._tmp / "t.txt"), "-o", str(self.out), "--db", str(self._db)]
        args += ["--ai-cache", str(self.ai_cache)]
        args += ["--audio-cache", str(self.audio), *extra]
        return main(args, ai_backend=FakeBackend(self._answer))

    def files_in_deck(self) -> int:
        with zipfile.ZipFile(self.out) as z:
            return len(json.loads(z.read("media")))

    def notes(self) -> dict[str, dict[str, str]]:
        """The fields of each note in the deck, by lemma without its stress mark."""
        with zipfile.ZipFile(self.out) as z:
            z.extract("collection.anki2", self._tmp)
        con = sqlite3.connect(self._tmp / "collection.anki2")
        rows = con.execute("SELECT flds FROM notes").fetchall()
        con.close()
        notes = [dict(zip(FIELDS, row[0].split("\x1f"), strict=True)) for row in rows]
        return {strip_stress(n["Lemma"]): n for n in notes}


def limit_azure(characters: int) -> None:
    usage.SETTINGS_PATH.write_text(
        f"[monthly_limits]\nazure_characters = {characters}\n", encoding="utf-8"
    )
