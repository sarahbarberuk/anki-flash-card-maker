from __future__ import annotations

import pytest

from anki_flashcard_maker.lemmatize import Lemmatizer


@pytest.fixture(scope="session")
def lemmatizer() -> Lemmatizer:
    return Lemmatizer()
