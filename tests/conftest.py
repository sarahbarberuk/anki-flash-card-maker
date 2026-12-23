from __future__ import annotations

from pathlib import Path

import anthropic
import pytest

from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.wiktionary.load import build_db

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"


@pytest.fixture(scope="session")
def lemmatizer() -> Lemmatizer:
    return Lemmatizer()


@pytest.fixture(scope="session")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The Wiktionary database built from the fixture lines."""
    path = tmp_path_factory.mktemp("db") / "ru.sqlite"
    build_db(FIXTURE, path)
    return path


@pytest.fixture(autouse=True)
def no_real_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never call the real API: no credentials, and building a client fails loudly."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("anki_flashcard_maker.ai.client.load_dotenv", lambda *a, **k: False)

    def refuse(*args: object, **kwargs: object) -> None:
        raise anthropic.AnthropicError("tests must not create a real Anthropic client")

    monkeypatch.setattr(anthropic.Anthropic, "__init__", refuse)


@pytest.fixture(autouse=True)
def no_real_tts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never call Azure: no credentials, and any request fails loudly."""
    for var in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION", "AZURE_SPEECH_VOICE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("anki_flashcard_maker.audio.client.load_dotenv", lambda *a, **k: False)

    def refuse(*args: object, **kwargs: object) -> bytes:
        raise AssertionError("tests must not call Azure")

    monkeypatch.setattr("anki_flashcard_maker.audio.client._open", refuse)
