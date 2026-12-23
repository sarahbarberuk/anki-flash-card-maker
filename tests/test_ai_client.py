"""AnthropicBackend with the SDK client replaced by a stub (no network)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from anki_flashcard_maker.ai.client import (
    MODEL,
    AIBatchFailed,
    AICredentialsError,
    AnthropicBackend,
)


class Out(BaseModel):
    results: list[str]


def _backend(parse: Any) -> AnthropicBackend:
    backend = AnthropicBackend()
    backend._client = SimpleNamespace(messages=SimpleNamespace(parse=parse))  # type: ignore[assignment]
    return backend


def test_sends_haiku_low_effort_structured_request() -> None:
    sent: dict[str, Any] = {}

    def parse(**kwargs: Any) -> Any:
        sent.update(kwargs)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=Out(results=["a"]))

    assert _backend(parse).complete("sys", "[]", Out) == Out(results=["a"])
    assert sent["model"] == MODEL == "claude-haiku-5-5"
    assert sent["output_config"] == {"effort": "low"}
    assert sent["output_format"] is Out
    assert sent["system"] == "sys"
    assert sent["messages"] == [{"role": "user", "content": "[]"}]


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_unusable_stop_reason_fails_the_batch(reason: str) -> None:
    def parse(**kwargs: Any) -> Any:
        return SimpleNamespace(stop_reason=reason, parsed_output=None)

    with pytest.raises(AIBatchFailed, match=reason):
        _backend(parse).complete("s", "[]", Out)


def test_missing_credentials() -> None:
    def parse(**kwargs: Any) -> Any:
        raise TypeError("Could not resolve authentication method. Expected one of api_key")

    with pytest.raises(AICredentialsError, match="--no-ai"):
        _backend(parse).complete("s", "[]", Out)


def test_real_client_is_blocked_in_tests() -> None:
    with pytest.raises(AICredentialsError):
        AnthropicBackend().complete("s", "[]", Out)
