from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import anthropic
import pytest
from fake_world import World

from anki_flashcard_maker import usage
from anki_flashcard_maker.audio import client
from anki_flashcard_maker.audio.synth import Pacer
from anki_flashcard_maker.lemmatize import Lemmatizer
from anki_flashcard_maker.wiktionary.load import build_db

FIXTURE = Path(__file__).parent / "fixtures" / "kaikki_sample.jsonl"


def _fail_skip_in_ci(report: pytest.CollectReport | pytest.TestReport) -> None:
    """GitHub sets CI. Nothing may be skipped there: a missing package or browser would
    otherwise turn whole files off unnoticed (D43)."""
    if os.environ.get("CI") and report.skipped and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = f"could not run in CI: {report.longrepr}"


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report() -> Generator[None, Any, pytest.CollectReport]:
    report: pytest.CollectReport = yield
    _fail_skip_in_ci(report)
    return report


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport() -> Generator[None, Any, pytest.TestReport]:
    report: pytest.TestReport = yield
    _fail_skip_in_ci(report)
    return report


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


@pytest.fixture(autouse=True)
def own_usage_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Tests never touch the owner's real usage record or settings."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr(usage, "USAGE_PATH", home / "state" / "usage.sqlite")
    monkeypatch.setattr(usage, "SETTINGS_PATH", home / "settings.toml")


@pytest.fixture
def world(tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """The real AzureBackend over a fake network, a fake AI, and an existing out.apkg."""
    world = World(tmp_path, db_path)
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    monkeypatch.setattr(client, "_open", world.open)
    monkeypatch.setattr(Pacer, "pause", lambda self, seconds: None)
    return world
