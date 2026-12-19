from __future__ import annotations

from pathlib import Path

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
