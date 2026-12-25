"""The Anthropic API backend (docs/decisions.md D31).

The key comes from the environment, or from a `.env` file in the current directory, at run
time. It is never logged or printed. Tests replace the backend with a fake (`AIBackend`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

import anthropic
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel

from anki_flashcard_maker.ai.pricing import cost
from anki_flashcard_maker.usage import UsageLedger

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
# Tokens the API may add around the prompt, such as its instructions for structured output.
OVERHEAD_TOKENS = 2000

T = TypeVar("T", bound=BaseModel)


class AIBatchFailed(Exception):
    """One API call gave no usable output (refusal, cut off, schema failure, API error)."""


class AITransientError(AIBatchFailed):
    """A passing problem (busy, rate limited, connection lost): worth trying again."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.retry_after = retry_after


class AICredentialsError(Exception):
    """No usable API credentials."""


CREDENTIALS_HINT = (
    "no Anthropic API credentials: set ANTHROPIC_API_KEY in .env or the environment, "
    "or pass --no-ai to make cards without AI"
)


class AIBackend(Protocol):
    model: str

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        """Send one request and return the response parsed into `schema`."""
        ...


class CheckFirst:
    """An AI backend that runs `check` before its first request. If that raises, nothing is
    sent. If everything is found in the cache, it never checks."""

    def __init__(self, backend: AIBackend, check: Callable[[], None]) -> None:
        self.model = backend.model
        self._backend = backend
        self._check: Callable[[], None] | None = check

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        if self._check is not None:
            self._check()
            self._check = None
        return self._backend.complete(system, payload, schema)


def _tokens(response: Any) -> tuple[int, int] | None:
    """The input and output tokens the reply says were used, if it says. We don't use prompt
    caching; if it ever appears, a write is priced at its dearest (double) and a read in full."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    written = 2 * (usage.cache_creation_input_tokens or 0)
    read = usage.cache_read_input_tokens or 0
    return usage.input_tokens + written + read, usage.output_tokens


def most_cost(model: str, system: str, payload: str, schema: type[BaseModel]) -> int:
    """The most one call could cost, in millionths of a dollar. A token is at least one byte."""
    text = system + payload + json.dumps(schema.model_json_schema())
    return cost(model, len(text.encode()) + OVERHEAD_TOKENS, MAX_TOKENS)


class AnthropicBackend:
    """Claude Haiku through `messages.parse` with structured output."""

    def __init__(self, model: str = MODEL) -> None:
        self.model = model
        self._client: anthropic.Anthropic | None = None

    def _get_client(self) -> anthropic.Anthropic:
        if self._client is None:
            # override=False (the default): a variable already set in the environment wins.
            load_dotenv(find_dotenv(usecwd=True))
            try:
                # The library would send a failed request again by itself, up to twice, without
                # us counting it. Our own retries are in `batch` (D55).
                self._client = anthropic.Anthropic(max_retries=0)
            except anthropic.AnthropicError:
                raise AICredentialsError(CREDENTIALS_HINT) from None
        return self._client

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        client = self._get_client()
        ledger = UsageLedger()
        # A failed call keeps this full amount.
        entry = ledger.reserve("anthropic", most_cost(self.model, system, payload, schema))
        try:
            response = client.messages.parse(
                model=self.model,
                max_tokens=MAX_TOKENS,
                output_config={"effort": "low"},
                system=system,
                messages=[{"role": "user", "content": payload}],
                output_format=schema,
            )
        except anthropic.AuthenticationError:
            raise AICredentialsError(CREDENTIALS_HINT) from None
        except anthropic.APIStatusError as err:
            reason = f"API error {err.status_code}"
            if err.status_code in (408, 409, 429) or err.status_code >= 500:
                wait = err.response.headers.get("retry-after", "")
                raise AITransientError(reason, float(wait) if wait.isdecimal() else None) from None
            raise AIBatchFailed(reason) from None
        except anthropic.APIConnectionError:
            raise AITransientError("could not reach the API") from None
        except ValueError as err:  # pydantic.ValidationError on a cut-off or malformed reply
            raise AIBatchFailed(f"unparseable reply: {type(err).__name__}") from None
        except TypeError as err:
            # Older SDK releases raise TypeError when no credentials can be resolved.
            if "auth" in str(err).lower():
                ledger.settle(entry, 0)  # nothing was sent
                raise AICredentialsError(CREDENTIALS_HINT) from None
            raise
        if (used := _tokens(response)) is not None:
            ledger.settle(entry, cost(self.model, *used))
        if response.stop_reason != "end_turn":
            raise AIBatchFailed(f"stop reason {response.stop_reason}")
        parsed = response.parsed_output
        if parsed is None:
            raise AIBatchFailed("empty reply")
        return parsed
