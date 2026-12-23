"""The Anthropic API backend (docs/decisions.md D31).

The key comes from the environment, or from a `.env` file in the current directory, at run
time. It is never logged or printed. Tests replace the backend with a fake (`AIBackend`).
"""

from __future__ import annotations

from typing import Protocol, TypeVar

import anthropic
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000

T = TypeVar("T", bound=BaseModel)


class AIBatchFailed(Exception):
    """One API call gave no usable output (refusal, cut off, schema failure, API error)."""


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
                self._client = anthropic.Anthropic()
            except anthropic.AnthropicError:
                raise AICredentialsError(CREDENTIALS_HINT) from None
        return self._client

    def complete(self, system: str, payload: str, schema: type[T]) -> T:
        client = self._get_client()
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
            raise AIBatchFailed(f"API error {err.status_code}") from None
        except anthropic.APIConnectionError:
            raise AIBatchFailed("could not reach the API") from None
        except ValueError as err:  # pydantic.ValidationError on a cut-off or malformed reply
            raise AIBatchFailed(f"unparseable reply: {type(err).__name__}") from None
        except TypeError as err:
            # Older SDK releases raise TypeError when no credentials can be resolved.
            if "auth" in str(err).lower():
                raise AICredentialsError(CREDENTIALS_HINT) from None
            raise
        if response.stop_reason != "end_turn":
            raise AIBatchFailed(f"stop reason {response.stop_reason}")
        parsed = response.parsed_output
        if parsed is None:
            raise AIBatchFailed("empty reply")
        return parsed
